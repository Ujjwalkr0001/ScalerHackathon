# Boli Khata

A voice-first shop ledger for the **Small business** track of Scaler × Wispr Flow's *India Runs on Voice* hackathon. It uses the browser's microphone and speech features, with a text field that also works with Wispr Flow dictation. The core app requires no API key or external service.

## Run with Docker

```bash
docker compose up --build
```

Open **http://localhost:3000**. Docker publishes port 3000 and stores SQLite data in the `shop_data` volume. The screen opens with sample inventory and sample nearby seller quotes. Sales, credit and reports start empty so the demo's accounting is honest.

You can also run `python server.py` with Python 3.10 or newer. No packages need to be installed.

## Try it

Tap the microphone in a browser that supports Web Speech Recognition, or type one of these commands:

- `Sell 2 kg sugar to Ramesh on credit`
- `Sell 1 packet milk to Asha paid`
- `Set sugar price to 52`
- `Restock sugar by 5`
- `Add item biscuits 20 packet at 10`
- `Ramesh paid 50`
- `Remind me tomorrow to call Ramesh`
- `Find sugar nearby`
- `Monthly summary`

The **Quick actions** forms cover the same workflows, including invoices with several items. The app reads replies aloud when the browser supports speech synthesis; the speaker icon turns this off.

## What it does

- Sales validate available stock, decrease it, and create printable invoices in one SQLite transaction.
- A credit sale adds to a customer balance; a later payment lowers that balance.
- New items, restocking and price changes update the database immediately.
- The monthly report shows sales, invoices, credit sales, cash collected and top items.
- Nearby seller quotes can be compared by price. The initial quotes are demo records, **not live prices**. Add a real seller's phone number to get a call link and confirm availability.
- Reminders appear in the app. Optional browser notifications work while the page is open and permission is granted; the app does not send SMS or background push messages.

## Voice and data notes

Speech recognition availability depends on the browser and its microphone permission. English (`en-IN`) command patterns are supported. If recognition is missing, type commands or use Wispr Flow to dictate into the command field. No microphone audio is stored by this app. The browser may use its own speech service for transcription.

For broader natural language commands, set `GROQ_API_KEY` in your environment or in a local `.env` before running Docker Compose. The app first tries its built-in patterns and calls Groq only when those do not match. The key stays on the server and is never sent to the browser. The optional integration uses [Groq's Chat Completions JSON mode](https://console.groq.com/docs/structured-outputs). The app remains fully usable without it. The Gnani keys are not needed because speech input and output use browser APIs.

The SQLite file is local to this deployment. For a real multi-shop rollout, add accounts, access controls, and a shared quote service. Demo quotes are stored in each app instance; sellers do not receive automatic messages.

## Test

```bash
python -m unittest discover -s tests -v
```

The tests cover sale and stock changes, invoice creation, credit repayment, price updates, reminders, nearby quotes, and the monthly report.
