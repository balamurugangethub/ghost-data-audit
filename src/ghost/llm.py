"""Model layer: multimodal screenshot reading and request-intent double-checking.

Two providers, picked from the environment:
  * Google Gemini (GEMINI_API_KEY) - free tier, plain HTTPS, no extra package;
  * Anthropic Claude (ANTHROPIC_API_KEY) - needs the `anthropic` package.
The deterministic engine stays authoritative: model output is cross-checked against the rules and
the reviewed transcription cache, and every disagreement is written to src/evaluation/.
With no key the pipeline runs fully offline from src/cache/vision_cache.json.
"""
import base64
import csv
import hashlib
import json
import os
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE_DIR = os.path.join(os.path.dirname(HERE), 'cache')
CONFIG = json.load(open(os.path.join(os.path.dirname(HERE), 'config.json')))['model']
PRICE = {  # USD per million tokens (input, output); Gemini free tier is $0
    'claude-opus-5-5': (4.0, 20.0), 'claude-sonnet-5-5': (2.0, 10.0), 'claude-haiku-5-5': (0.10, 0.50)}

VISION_PROMPT = (
    'This is a screenshot of an internal Northstar Shop business tool. Transcribe the visible facts as plain '
    'text lines, copying every value exactly (identifiers such as user_*, account_*, support_*, export_*, '
    'backup_*, data_flow_*, search_*, analytics_*, marketing_*, audit_record_*, names, emails, phones, '
    'statuses, timestamps). Format:\n'
    'page: <breadcrumb / page title / header facts>\n'
    'subject: <identifiers of the single customer or record the whole page is about; omit this line if the '
    'page lists many unrelated customers>\n'
    'then ONE line per table row or detail panel, cells separated by " | ", with the row\'s own identifier '
    'first. Merge a selected row\'s detail panel into that row\'s line. Prefix timeline lines with '
    '"activity |" and history lines with "history |". Do not interpret, summarize or add facts.')
INTENT_PROMPT = (
    'Each numbered item is a message a customer sent to an online shop. For each, decide whether the '
    'customer is asking for their account or personal data to be deleted, erased or closed (including asking '
    'to confirm/verify that a deletion happened or to finish one). Access, export, correction, marketing '
    'opt-out, login help, or an explicit "do not delete" are NOT deletion. Reply with a JSON array of '
    'objects {"id": <number>, "deletion": true|false} covering every item.\n\n')


class Base:
    model = None

    def __init__(self):
        self.usage = {}
        self.cache_path = os.path.join(CACHE_DIR, 'llm_cache.json')
        self.cache = json.load(open(self.cache_path, encoding='utf-8')) if os.path.exists(self.cache_path) else {}
        self.cache_hits = 0

    def _cached(self, key_obj, fn):
        h = hashlib.sha256(json.dumps([self.model, key_obj], sort_keys=True).encode()).hexdigest()
        if h in self.cache:
            self.cache_hits += 1
            return self.cache[h]
        text = fn()
        self.cache[h] = text
        os.makedirs(CACHE_DIR, exist_ok=True)
        json.dump(self.cache, open(self.cache_path, 'w', encoding='utf-8'), indent=0, ensure_ascii=False)
        return text

    def _count(self, model, inp, out):
        u = self.usage.setdefault(model, {'calls': 0, 'input_tokens': 0, 'output_tokens': 0})
        u['calls'] += 1
        u['input_tokens'] += inp
        u['output_tokens'] += out

    def classify_intents(self, texts, batch=CONFIG['intent_batch_size']):
        """text -> True/False (None when the model gave no usable answer)."""
        out = {}
        uniq = sorted(set(texts))
        for i in range(0, len(uniq), batch):
            chunk = uniq[i:i + batch]
            prompt = INTENT_PROMPT + '\n'.join(f'{j + 1}. {t}' for j, t in enumerate(chunk))
            try:
                raw = self._cached(['intent', chunk], lambda: self.complete_text(prompt, json_out=True))
                items = json.loads(raw[raw.find('['):raw.rfind(']') + 1])
                for it in items:
                    j = int(it['id']) - 1
                    if 0 <= j < len(chunk):
                        out[chunk[j]] = bool(it['deletion'])
            except Exception as e:
                print(f'  intent batch {i // batch + 1} failed: {type(e).__name__}')
        return out

    def transcribe(self, path):
        data = base64.b64encode(open(path, 'rb').read()).decode()
        digest = hashlib.sha256(data.encode()).hexdigest()
        return self._cached(['vision', digest, VISION_PROMPT], lambda: self.complete_image(VISION_PROMPT, data))

    def write_usage(self, path, n_requests):
        json.dump({'provider': self.provider, 'model_usage': self.usage, 'cache_hits': self.cache_hits,
                   'requests': n_requests}, open(path, 'w'), indent=2)


class Gemini(Base):
    provider = 'Google Gemini API (free tier)'
    URL = 'https://generativelanguage.googleapis.com/v1beta/models/{}:generateContent'

    def __init__(self, key):
        super().__init__()
        self.key = key
        self.models = [os.environ.get('GHOST_MODEL', CONFIG['gemini'][0])] + CONFIG['gemini'][1:]
        self.model = self.models[0]

    def _post(self, parts, json_out):
        body = {'contents': [{'parts': parts}], 'generationConfig': {'temperature': 0}}
        if json_out:
            body['generationConfig']['responseMimeType'] = 'application/json'
        last = None
        for model in self.models:
            for attempt in range(4):
                req = urllib.request.Request(self.URL.format(model), data=json.dumps(body).encode(),
                                             headers={'x-goog-api-key': self.key, 'Content-Type': 'application/json'})
                try:
                    r = json.load(urllib.request.urlopen(req, timeout=300))
                except urllib.error.HTTPError as e:
                    last = f'HTTP {e.code}'
                    if e.code in (429, 500, 503):
                        time.sleep(15 * (attempt + 1))   # free tier: per-minute limits
                        continue
                    break
                except (TimeoutError, urllib.error.URLError) as e:   # overloaded free tier: retry
                    last = type(e).__name__
                    time.sleep(10)
                    continue
                m = r.get('usageMetadata', {})
                self._count(model, m.get('promptTokenCount', 0),
                            m.get('candidatesTokenCount', 0) + m.get('thoughtsTokenCount', 0))
                cand = (r.get('candidates') or [{}])[0]
                return ''.join(p.get('text', '') for p in cand.get('content', {}).get('parts', []))
        raise RuntimeError(f'Gemini unavailable ({last})')

    def complete_text(self, prompt, json_out=False):
        return self._post([{'text': prompt}], json_out)

    def complete_image(self, prompt, b64png):
        return self._post([{'inline_data': {'mime_type': 'image/png', 'data': b64png}}, {'text': prompt}], False)


class Claude(Base):
    provider = 'Anthropic'

    def __init__(self, key):
        super().__init__()
        import anthropic  # imported lazily so offline runs need no SDK
        self.c = anthropic.Anthropic(api_key=key)
        self.model = os.environ.get('GHOST_MODEL', CONFIG['anthropic'])

    def _msg(self, content):
        # Opus 5.5 always thinks; low effort keeps these narrow calls cheap
        r = self.c.messages.create(model=self.model, max_tokens=8192, output_config={'effort': 'low'},
                                   messages=[{'role': 'user', 'content': content}])
        if r.stop_reason == 'refusal':
            raise RuntimeError('model refused')
        self._count(self.model, r.usage.input_tokens, r.usage.output_tokens)
        return ''.join(b.text for b in r.content if b.type == 'text')

    def complete_text(self, prompt, json_out=False):
        return self._msg([{'type': 'text', 'text': prompt}])

    def complete_image(self, prompt, b64png):
        return self._msg([{'type': 'image', 'source': {'type': 'base64', 'media_type': 'image/png', 'data': b64png}},
                          {'type': 'text', 'text': prompt}])


def from_env():
    if os.environ.get('GEMINI_API_KEY'):
        return Gemini(os.environ['GEMINI_API_KEY'].strip())
    if os.environ.get('ANTHROPIC_API_KEY'):
        try:
            return Claude(os.environ['ANTHROPIC_API_KEY'])
        except Exception:
            return None
    return None


def vision_cache(root, llm=None, report_path=None):
    """file_path -> screenshot transcription.

    The committed cache holds reviewed transcriptions. When a model is configured, every screenshot
    is re-read live and parsed; the live text is used when it yields exactly the same records,
    identifiers and states as the reviewed one, otherwise the reviewed text is kept and the
    disagreement is reported (a model misreading must never change an audit answer silently).
    """
    from .evidence import catalog_aliases, document_obs
    path = os.path.join(CACHE_DIR, 'vision_cache.json')
    cache = json.load(open(path, encoding='utf-8')) if os.path.exists(path) else {}
    reviewed = {k: (v['text'] if isinstance(v, dict) else v) for k, v in cache.items() if not k.startswith('_')}
    if not llm:
        return reviewed
    acts = list(csv.DictReader(open(os.path.join(root, 'system_activity.csv'), encoding='utf-8')))
    aliases = catalog_aliases(acts)

    def facts(text, fp):
        return sorted((o.rid, tuple(sorted(o.keys)), o.status, o.exists)
                      for o in document_obs('x', 'x', fp, text, aliases, line_mode=True))

    out, report = {}, []
    for f in csv.DictReader(open(os.path.join(root, 'evidence_files.csv'), encoding='utf-8')):
        fp = f['file_path']
        if not fp.lower().endswith(('.png', '.jpg', '.jpeg')):
            continue
        try:
            live = llm.transcribe(os.path.join(root, fp))
        except Exception as e:
            live, err = None, f'{type(e).__name__}: {e}'
        else:
            err = None
        ref = reviewed.get(fp)
        if live is None:
            out[fp] = ref
            report.append({'file': fp, 'result': 'model_error', 'detail': err})
            continue
        lf, rf = facts(live, fp), facts(ref or '', fp)
        if ref is None or lf == rf:
            out[fp] = live
            report.append({'file': fp, 'result': 'agree' if ref else 'model_only', 'records': len(lf)})
        else:
            out[fp] = ref
            report.append({'file': fp, 'result': 'disagree_kept_reviewed',
                           'model_only': [list(x) for x in lf if x not in rf],
                           'reviewed_only': [list(x) for x in rf if x not in lf]})
    if report_path:
        json.dump(report, open(report_path, 'w', encoding='utf-8'), indent=1, ensure_ascii=False)
    return {k: v for k, v in out.items() if v}
