# Chotu

[View the 8-page project pitch (PDF)](docs/Chotu_Hackathon_Pitch.pdf).

A conversational shop assistant for the **Small business** track of Scaler × Wispr Flow's *India Runs on Voice* hackathon. Speak into the microphone: Gnani transcribes, OpenAI understands the conversation, the app updates SQLite, and Gnani speaks a confirmation. Inventory, credit book, nearby sellers, reminders, and reports also have their own screens.

## Run with Docker

```bash
docker compose up --build
```

Open **http://localhost:3000**. Docker publishes port 3000 and stores SQLite data in the `shop_data` volume. A new installation starts with an empty inventory, credit book, seller list, reminders, and reports. Add your first item by voice or with **Add item**.

You can also run `python server.py` with Python 3.10 or newer. The server reads an optional local `.env` automatically. On Windows, install `tzdata` if Python cannot find the Asia/Kolkata time zone.

## Try it

Tap the microphone, speak, then pause or tap again to send. The app records up to 25 seconds of mono WAV. Choose **Auto · English / हिन्दी**, **English**, or **हिन्दी**. Auto detects English/Hindi and keeps the language for short follow-up answers. Hindi mode gives Hindi confirmations and questions. Enable **Hands-free follow-ups** to answer a follow-up question without tapping the mic again. You can also type or use Wispr Flow in the message field.

Example conversation, starting with an empty shop:

> You: Add 10 kg sugar at 50 rupees per kg.
>
> Chotu: Okay. Added Sugar with 10 kg at ₹50.00 each.
>
> You: I sold sugar for 200 rupees.
>
> Chotu: Got it, ₹200.00 of Sugar. How many kg did you sell?
>
> You: 2 kg, paid in cash.
>
> Chotu: Okay, I've recorded a sale of ₹200.00 and updated the stock. Bill number 1 is ready.

Add products before selling them. The app asks for quantity because a rupee amount alone does not tell it how much stock was sold. It keeps the stated sale amount, uses the actual quantity to reduce stock, and leaves the inventory's general selling price unchanged. For credit it asks for a customer name. Say `cancel` to discard a pending action.

Other examples:

- `Sell 2 kg sugar to Ramesh on credit`
- `Sell 1 packet milk to Asha paid`
- `Set sugar price to 52`
- `Restock sugar by 5`
- `Add item biscuits 20 packet at 10`
- `Ramesh paid 50`
- `Remind me tomorrow to call Ramesh`
- `Find sugar nearby`
- `Monthly summary`
- `How much sugar do I have left?`
- `Cheeni ka rate 54 rupees kar do`

The **Quick actions** forms cover the same workflows, including invoices with several items. The conversation stays visible; an invoice appears as a button in the conversation. The speaker button turns spoken replies off, and **Listen again** replays a reply. Conversation history and pending details survive a refresh, and requests have identifiers to prevent a retried message from recording a sale twice.

## What it does

- Sales validate available stock, decrease it, and create printable invoices in one SQLite transaction.
- A credit sale adds to a customer balance; a later payment lowers that balance.
- New items, restocking and price changes update the database immediately.
- The monthly report shows sales, invoices, credit sales, cash collected and top items.
- Nearby seller quotes can be compared by price. Quotes are entered by the shopkeeper, **not live prices**. Add a seller's phone number to get a call link and confirm availability.
- Reminders appear in the app. Optional browser notifications work while the page is open and permission is granted; the app does not send SMS or background push messages.

## Voice and data notes

Copy `.env.example` to `.env` and set `OPENAI_API_KEY`, `GNANI_STT_KEY`, and `GNANI_TTS_KEY` to enable the full conversation and voice path. The local `.env` is ignored by Git and excluded from the Docker build. Docker Compose passes keys into the container; Python reads `.env` when run directly. The browser receives no API keys. A deployment without `.env` still starts: core command patterns, all ledger screens and forms, and browser speech where available continue working.

The assistant uses [OpenAI structured outputs](https://developers.openai.com/api/docs/guides/structured-outputs?api-mode=chat), with `gpt-4.1-mini` by default. [Gnani STT](https://docs.gnani.ai/api/STT/speech-to-text) uses Prisma v3.0; [Gnani TTS](https://docs.gnani.ai/api/TTS/tts-inference) uses Timbre v3.0 with the multilingual Shivani voice. The sample environment lists the model and voice overrides. Amounts, dates, quantities, and bill numbers are converted to spoken words in the chosen language. The server repairs streaming WAV length headers, and the browser decodes the complete reply before playing from its first sample through a persistent audio context. Recent voice replies are cached in memory. If Gnani STT is unavailable but OpenAI is set, recorded audio uses [OpenAI transcription](https://developers.openai.com/api/docs/guides/speech-to-text). If Gnani TTS is unavailable, the app shows the error and uses a matching browser voice when installed. A rejected or expired key is shown clearly.

Microphone recording needs permission and a secure context (localhost or HTTPS). Voice audio is sent to the configured speech provider for transcription; chat history and the shop snapshot are sent to OpenAI when flexible interpretation is needed. This app does not save audio files. Records and conversation history are stored in SQLite. Stock and customer balance answers come from the database, and the AI never directly writes to it.

The SQLite file is local to this deployment. For a real multi-shop rollout, add accounts, access controls, and a shared quote service. Seller quotes are stored in each app instance; sellers do not receive automatic messages. To deliberately reset every saved record later, run `docker compose down --volumes` before starting the app again.

## Test

```bash
python -m unittest discover -s tests -v
node --test tests/playback.test.cjs
```

The tests cover sale and stock changes, invoice creation, amount-only sale clarification, credit follow-ups and repayment, duplicate requests, separate conversations, cancellation, price updates, reminders, nearby quotes, and the monthly report. Browser QA also checks the microphone recording path and spoken replies with a generated test recording; manual microphone quality depends on the device and room noise.
