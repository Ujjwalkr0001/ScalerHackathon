"""Server-side voice providers. Credentials never enter browser responses."""
import json
import os
from pathlib import Path
import urllib.error
import urllib.request
import uuid
import io
import wave
from functools import lru_cache
from speech import speech_text


def load_env():
    path = Path(__file__).parent / '.env'
    if path.exists():
        for line in path.read_text(encoding='utf-8').splitlines():
            if '=' in line and not line.lstrip().startswith('#'):
                name, value = line.split('=', 1)
                os.environ.setdefault(name.strip(), value.strip().strip('\"\''))


load_env()


class ProviderError(Exception):
    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


def key(name):
    value = os.environ.get(name, '').strip()
    return '' if value.startswith(('your_', 'placeholder')) else value


def configured():
    return {'groq': bool(key('GROQ_API_KEY')), 'stt': bool(key('GNANI_STT_KEY')),
            'tts': bool(key('GNANI_TTS_KEY'))}


def request(url, body, headers, provider):
    req = urllib.request.Request(url, data=body, headers={**headers, 'User-Agent': 'BoliKhata/1.0'}, method='POST')
    try:
        with urllib.request.urlopen(req, timeout=25) as response:
            return response.read()
    except urllib.error.HTTPError as error:
        # Return a clear status, never an upstream payload that might echo credentials.
        reason = {401: 'key was rejected', 402: 'account has insufficient credits',
                  403: 'account does not have access', 429: 'rate limit reached'}.get(error.code, 'request failed')
        try:
            detail = json.loads(error.read()).get('error', {})
            code = detail.get('code') if isinstance(detail, dict) else None
        except (ValueError, AttributeError):
            code = None
        raise ProviderError(f'{provider}: {reason} (HTTP {error.code}).', code=code) from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise ProviderError(f'{provider} could not be reached. Try again in a moment.') from None


def groq(messages, schema=None):
    if not key('GROQ_API_KEY'):
        raise ProviderError('Groq key is not set. Built-in shop commands still work.')
    body = {'model': os.environ.get('GROQ_MODEL', 'openai/gpt-oss-120b'),
            'messages': messages, 'response_format': {'type': 'json_object'},
            'temperature': 0.1, 'max_completion_tokens': 2400}
    if 'gpt-oss' in body['model']:
        body['reasoning_effort'] = 'low'
    if schema:
        body['response_format'] = {'type': 'json_schema', 'json_schema': {'name': 'shop_intent', 'strict': True, 'schema': schema}}
    try:
        try:
            raw = request('https://api.groq.com/openai/v1/chat/completions', json.dumps(body).encode(),
                          {'Authorization': 'Bearer ' + key('GROQ_API_KEY'), 'Content-Type': 'application/json'}, 'Groq')
        except ProviderError as error:
            if error.code != 'json_validate_failed' or not schema:
                raise
            # A provider validation failure has not performed any ledger operation.
            # Retry once in JSON mode; the domain layer still validates every field.
            body['response_format'] = {'type': 'json_object'}
            body['messages'] = messages + [{'role': 'system', 'content': 'Return a flat JSON object matching this schema. Include all keys, use null for unused values, and include total:null for an item with no stated sale amount. Schema: ' + json.dumps(schema)}]
            raw = request('https://api.groq.com/openai/v1/chat/completions', json.dumps(body).encode(),
                          {'Authorization': 'Bearer ' + key('GROQ_API_KEY'), 'Content-Type': 'application/json'}, 'Groq')
        result = json.loads(raw)
        return json.loads(result['choices'][0]['message']['content'])
    except (ValueError, KeyError, IndexError, TypeError):
        raise ProviderError('The assistant returned an incomplete answer. Please try again.') from None


def multipart(fields, audio, file_field):
    boundary = 'Boli' + uuid.uuid4().hex
    parts = []
    for name, value in fields.items():
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{file_field}"; filename="speech.wav"\r\nContent-Type: audio/wav\r\n\r\n'.encode() + audio + b'\r\n')
    parts.append(f'--{boundary}--\r\n'.encode())
    return b''.join(parts), 'multipart/form-data; boundary=' + boundary


def transcribe(audio, language='en-IN'):
    if not audio.startswith(b'RIFF') or len(audio) < 1000:
        raise ProviderError('Please record a short voice message first.')
    if key('GNANI_STT_KEY'):
        fields = {'language_code': 'indic-auto' if language == 'auto' else language, 'format': 'transcribe', 'model': os.environ.get('GNANI_STT_MODEL', 'prisma-v3.0')}
        body, content_type = multipart(fields, audio, 'audio_file')
        result = request('https://api.vachana.ai/stt/v3', body,
                         {'X-API-Key-ID': key('GNANI_STT_KEY'), 'Content-Type': content_type}, 'Gnani speech recognition')
        text = json.loads(result).get('transcript', '')
    elif key('GROQ_API_KEY'):
        fields = {'model': 'whisper-large-v3-turbo'}
        if language != 'auto': fields['language'] = language[:2]
        body, content_type = multipart(fields, audio, 'file')
        result = request('https://api.groq.com/openai/v1/audio/transcriptions', body,
                         {'Authorization': 'Bearer ' + key('GROQ_API_KEY'), 'Content-Type': content_type}, 'Groq speech recognition')
        text = json.loads(result).get('text', '')
    else:
        raise ProviderError('Speech key is not set. Use browser dictation or type your message.')
    if not isinstance(text, str) or not text.strip():
        raise ProviderError("I didn't hear any words. Please try again.")
    return text.strip()


def synthesize(text, language='en-IN'):
    if not key('GNANI_TTS_KEY'):
        raise ProviderError('Gnani voice key is not set. Browser spoken replies are available.')
    language = language if language in {'en-IN', 'hi-IN'} else ('hi-IN' if any('\u0900' <= c <= '\u097f' for c in text) else 'en-IN')
    model = os.environ.get('GNANI_TTS_MODEL', 'timbre-v3.0')
    voice = os.environ.get('GNANI_TTS_VOICE') or ('Shivani' if model == 'timbre-v3.0' else ('Nalini' if language == 'hi-IN' else 'Kaveri'))
    return _synthesize(speech_text(text, language), language, model, voice)


def repair_wav(audio):
    """Replace the provider's streaming (0xffffffff) lengths with actual PCM lengths."""
    try:
        with wave.open(io.BytesIO(audio), 'rb') as source:
            channels, width, rate = source.getnchannels(), source.getsampwidth(), source.getframerate()
            frames = source.readframes(source.getnframes())
        if not frames:
            raise ValueError('Empty audio')
        output = io.BytesIO()
        with wave.open(output, 'wb') as target:
            target.setnchannels(channels); target.setsampwidth(width); target.setframerate(rate)
            # A short lead-in lets a sleeping output device settle before the first word.
            target.writeframes(b'\0' * (int(rate * 0.18) * channels * width) + frames)
        return output.getvalue()
    except (wave.Error, EOFError, ValueError):
        raise ProviderError('The voice service returned an invalid audio file. Please replay the reply.') from None


@lru_cache(maxsize=24)
def _synthesize(text, language, model, voice):
    body = {'text': text, 'model': model, 'voice': voice, 'language': language, 'speed': 1.0,
            'audio_config': {'container': 'wav', 'encoding': 'linear_pcm', 'sample_rate': 24000,
                             'num_channels': 1, 'sample_width': 2}}
    result = request('https://api.vachana.ai/api/v1/tts/inference', json.dumps(body).encode(),
                     {'X-API-Key-ID': key('GNANI_TTS_KEY'), 'Content-Type': 'application/json'}, 'Gnani voice')
    if not result.startswith(b'RIFF'):
        raise ProviderError('Gnani did not return playable audio.')
    return repair_wav(result)
