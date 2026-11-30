import io
import struct
import unittest
import wave
from speech import speech_text, number_words, HI_SMALL, reply_language
from services import repair_wav


class SpeechTests(unittest.TestCase):
    def test_streaming_wav_has_real_duration_and_keeps_all_samples(self):
        pcm = struct.pack('<h', 1200) * 24000
        buffer = io.BytesIO()
        with wave.open(buffer, 'wb') as wav:
            wav.setnchannels(1); wav.setsampwidth(2); wav.setframerate(24000); wav.writeframes(pcm)
        broken = bytearray(buffer.getvalue())
        struct.pack_into('<I', broken, 4, 0xffffffff)
        struct.pack_into('<I', broken, 40, 0xffffffff)
        fixed = repair_wav(bytes(broken))
        self.assertEqual(struct.unpack_from('<I', fixed, 4)[0], len(fixed) - 8)
        with wave.open(io.BytesIO(fixed)) as wav:
            self.assertAlmostEqual(wav.getnframes()/wav.getframerate(), 1.18, places=2)
            self.assertEqual(wav.readframes(wav.getnframes())[-len(pcm):], pcm)

    def test_currency_and_bill_pronunciation_in_both_languages(self):
        original = "Okay, I've recorded the sale for ₹104.00 and updated your stock. Invoice #4 is ready."
        english = speech_text(original, 'en-IN')
        self.assertTrue(english.startswith("Okay, I've recorded"))
        self.assertIn('one hundred and four rupees', english)
        self.assertIn('bill number four', english)
        hindi = speech_text('₹104.50 की बिक्री दर्ज है। बिल नंबर 4 तैयार है।', 'hi-IN')
        self.assertIn('एक सौ चार रुपये और पचास पैसे', hindi)
        self.assertIn('बिल नंबर चार', hindi)
        self.assertNotRegex(hindi, r'[0-9₹#]')
        self.assertEqual(speech_text(english), english)

    def test_hindi_number_catalog_and_followup_language(self):
        self.assertEqual(len(HI_SMALL), 100)
        self.assertEqual(number_words(52, 'hi-IN'), 'बावन')
        self.assertEqual(number_words(104000, 'hi-IN'), 'एक लाख चार हज़ार')
        self.assertEqual(reply_language('चीनी बेची है', 'auto'), 'hi-IN')
        self.assertEqual(reply_language('2 kg', 'auto', 'hi-IN'), 'hi-IN')
        self.assertEqual(reply_language('How much is left?', 'auto', 'hi-IN'), 'en-IN')
