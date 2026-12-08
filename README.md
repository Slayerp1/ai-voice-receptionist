<p align="center">
  <img src="docs/banner.svg" alt="AI voice receptionist: an after hours maintenance line that triages tenant calls, logs a work order and texts the ticket number" width="100%">
</p>

# AI voice receptionist

This repository is an after hours maintenance line for property managers. A tenant calls a Sent number, the assistant says that it is an AI, asks the safety questions first, logs a work order with an urgency level and texts the ticket number through the Sent API. A real emergency is put through to the on-call number. Sent does the speech to text and text to speech. A language model that you choose drives the conversation, and the app enforces every safety and triage rule in code.

It runs in two ways that share the same code. Always on, on Render or in Docker, the app connects out to Sent. Serverless, on Vercel, Sent connects in to the app for each call.

<p>
  <a href="https://github.com/sentdm-examples/ai-voice-receptionist/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/sentdm-examples/ai-voice-receptionist/actions/workflows/ci.yml/badge.svg"></a>
  <img alt="Python 3.12" src="https://img.shields.io/badge/Python-3.12-3776ab?logo=python&logoColor=white">
  <img alt="mypy strict" src="https://img.shields.io/badge/mypy-strict-2a6db2.svg">
  <img alt="sentdm 0.57.0" src="https://img.shields.io/badge/sentdm-0.57.0-266df0.svg">
  <img alt="sentdm-voice-agents 0.2.0" src="https://img.shields.io/badge/sentdm--voice--agents-0.2.0-266df0.svg">
  <img alt="License MIT" src="https://img.shields.io/badge/license-MIT-green.svg">
</p>

**Key Sent integration files**

- [`receptionist/voice.py`](receptionist/voice.py) connects to Sent with the Voice Agents SDK and maps each call event to the conversation.
- [`receptionist/voice_server.py`](receptionist/voice_server.py) serves `/voice/ws` for the agent that Sent dials, and [`receptionist/handshake.py`](receptionist/handshake.py) verifies the signed handshake.
- [`receptionist/sentclient.py`](receptionist/sentclient.py) is the only module that imports the Sent SDK: texts, voice agents, numbers, webhooks and templates.
- [`receptionist/webhooks.py`](receptionist/webhooks.py) and [`receptionist/verify.py`](receptionist/verify.py) verify `call.*` and message events and apply them once.
- [`receptionist/webcall.py`](receptionist/webcall.py) picks the number for a browser call and mints the voice token through `sentclient.py`.
- [`receptionist/cli.py`](receptionist/cli.py) creates the voice agent, binds a number, registers the webhook, creates the templates and runs `doctor`.

## The problem

A maintenance request that arrives at night is either an emergency or a leaking tap, and the person who answers has to tell which. Tenants reach a voicemail box, the on-call technician is woken for a dripping faucet, or a gas smell waits until the office opens. A generic phone bot makes it worse: it never asks the safety questions, it decides urgency by itself and it can be talked into reading another tenant's ticket.

## What this repo solves

| Problem | How the repo handles it |
| --- | --- |
| Tenants reach voicemail | The assistant answers every call on a Sent voice number, up to a limit you set. |
| Safety questions get skipped | `report_issue` refuses a report that lacks the four safety answers as real true or false values. |
| The model decides what an emergency is | Any yes to a safety question makes the work order an emergency and starts the transfer to the on-call number, whatever category or urgency the model chose. |
| Everything wakes the on-call person | The triage rules in `MAINTENANCE_RULES` give each category an urgency and an action: `transfer`, `alert` or `next_day`. |
| The same problem is reported twice | A second report from the same number for the same unit and category inside the duplicate window joins the open ticket. |
| Prompt injection by voice | A tenant can read only the tickets of the number they are calling from, and no tool accepts a phone number or a ticket number. |
| The model is slow or down | The assistant apologises once and transfers to the on-call number, or to the front desk when there is none. |
| The text fails after the ticket is logged | The ticket stays, the tenant hears the ticket number, and the admin page offers a resend. |
| The transfer does not connect | The ticket stays logged and is flagged `needs_office`. |
| Not knowing if the setup works | `doctor` and the readiness card test the key, the numbers, the agent, the binding, the webhook, the model, the on-call number and the templates against the real account. |

**Contents:** [Demo](#demo) · [How it works](#how-it-works) · [Choose where to run it](#choose-where-to-run-it) · [Features](#features) · [Tenant rules](#tenant-rules) · [Stack](#stack) · [Quick start](#quick-start) · [Screenshots](#screenshots) · [Behaviour](#behaviour) · [Key integration points](#key-integration-points) · [Failure behavior](#failure-behavior) · [Security design](#security-design) · [Configuration](#configuration) · [API](#api) · [Project layout](#project-layout) · [Deploying](#deploying) · [Deploy on Vercel](#deploy-on-vercel) · [Requirements](#requirements) · [What was tested](#what-was-tested) · [FAQ](#faq)

## Demo

<p align="center">
  <img src="docs/demo.gif" alt="A scroll through the admin page with its stats, readiness card, call list and work orders, then a ticket and a call transcript" width="800">
</p>

The recording scrolls through the admin page of the demo database that `python scripts/seed_demo.py` builds from simulated scripted calls. It shows a ticket and a call transcript. No recording of a real call exists.

To try a conversation without a phone, run `python -m receptionist.cli chat`. It uses your model key, plays a pretend call and makes no connection to Sent and sends no texts.

```text
$ python -m receptionist.cli chat
Receptionist: Thank you for calling Cedar Court Apartments. This is the AI maintenance assistant. What is wrong?
You: The kitchen sink is leaking
Receptionist: (the model answers here, starting with the safety questions)
```

## How it works

The app speaks the Sent voice protocol in one of two ways. Always on, it holds one WebSocket open to Sent. Serverless, Sent opens one WebSocket to the app for each call. Either way Sent answers each call on a bound number, turns speech into text and sends it to the app. The app asks a language model what to say, runs the tools and sends the text back for Sent to speak.

![Sequence of one call](docs/flow.svg)

1. **Call:** A tenant dials a bound number. Sent sends `session.start` to the app. In always on mode it arrives on the WebSocket that the app holds open. In serverless mode Sent first opens a WebSocket to `/voice/ws` and signs the handshake with the agent's signing secret. Sent closes it after `session.end`.
2. **Greet and ask:** The app says the greeting, which names the property company and says that the caller is talking to an AI. The assistant then asks the four safety questions, one at a time. Each `user.said` frame becomes a turn for the language model.
3. **Decide:** The model answers with text and tool calls. The app runs the tools, which enforce the rules, and returns plain text results.
4. **Log:** `report_issue` writes the work order in one transaction, applies the triage rules and the duplicate window, and sends the ticket text with an idempotency key built from the ticket number and its revision.
5. **Escalate:** A yes to a safety question, or a rule with the action `transfer`, puts the call through to the on-call number. A rule with the action `alert` texts the on-call number and leaves the call alone.
6. **Hang up:** The model says goodbye and calls `end_call`. The `hangup` tool runs after the goodbye has played.
7. **Record:** Sent posts `call.*` and message events to the webhook. They update the call log and the text status.

| Part | File |
| --- | --- |
| Sent connection, one task per call | `receptionist/voice.py` (always on), `receptionist/voice_server.py` (serverless), `receptionist/calls.py` |
| Conversation engine | `receptionist/conversation.py` |
| Tools and their rules | `receptionist/tools.py`, `receptionist/workorders.py`, `receptionist/schedule.py` |
| Language model clients | `receptionist/llm.py`, `receptionist/providers.py` |
| System prompt written for speech | `receptionist/prompt.txt`, `receptionist/prompt.py` |
| Ticket texts | `receptionist/sms.py`, `receptionist/sentclient.py`, `receptionist/templates/` |
| Webhooks and call log | `receptionist/webhooks.py`, `receptionist/calllog.py`, `receptionist/messages.py` |
| Admin page and API | `receptionist/api.py`, `receptionist/static/` |
| Readiness checks | `receptionist/readiness.py` |
| Call from your browser | `receptionist/webcall.py`, `receptionist/static/js/webcall.js`, `receptionist/static/vendor/sent-voice-client/` |

## Choose where to run it

The conversation engine, the tools, the admin page and the webhook are the same in both modes. Only the way a call reaches the app differs, and `VOICE_MODE` selects it.

| | Always on | Serverless |
| --- | --- | --- |
| Where | Render, Docker or any machine that keeps a process running | Vercel |
| `VOICE_MODE` | `connect`, the default | `serve`, the default on Vercel |
| Who opens the WebSocket | The app connects out to Sent and holds it | Sent dials the app, one WebSocket to `/voice/ws` for each call |
| Public address for calls | Not needed | Required: an `https` address on a public host |
| Database | SQLite or Postgres | Postgres, because a function keeps no files |
| Longest call | `MAX_CALL_SECONDS`, 600 by default | 270 by default. A function stops after 300 seconds on Hobby and 800 on Pro |
| Instances | One | As many as the traffic needs |
| Agent record at Sent | No `websocket_url` | A `websocket_url` and a signing secret |
| Create the agent with | `python -m receptionist.cli agent create` | `python -m receptionist.cli agent create --websocket-url wss://YOUR-PROJECT.vercel.app/voice/ws` |

Always on is the simplest setup and needs no public address to take calls. Serverless runs only when a call or a page request arrives, and it ends a call at the function limit. [Deploying](#deploying) has the steps for each.

## Features

The assistant asks safety questions first, logs work orders with an urgency level, texts the ticket number to the caller ID or to another number that it reads back digit by digit, tells a tenant the state of their own tickets, puts an emergency through to the on-call number, and handles corrections, interruptions, silence, long calls and several calls at once. The admin page lists calls with transcripts, work orders with text status and a readiness card. A Call from your browser card places a call to the assistant from the admin page with the computer microphone, so a first try needs no phone and no tunnel. See [docs/features.md](docs/features.md) for the full list.

## Tenant rules

These rules are the core of the product. They live in code and do not depend on the prompt.

### Safety questions first

The assistant asks four questions before anything else: is there a gas smell, is a carbon monoxide alarm sounding, is there water near an outlet or the breaker box, is there fire, smoke or sparking. `report_issue` refuses a report that lacks one of the four answers as a real true or false.

### Any yes is an emergency

A yes to any safety question makes the work order an emergency and puts the call through to `ON_CALL_NUMBER`, whatever category or urgency the model chose. An emergency skips the callback number read back, so the transfer never waits for it. When an argument of the report is refused, the transfer still happens.

### Triage rules

`MAINTENANCE_RULES` is one setting with entries of the form `Category label:urgency:action`, separated by semicolons. The urgency is `emergency`, `urgent` or `routine`. The action is `transfer`, `alert` or `next_day`. An emergency always uses `transfer`. The app refuses to start when an entry is malformed, and the error names the entry. These are the sample defaults, to be replaced with the rules of the real company:

| Category | Urgency | Action |
| --- | --- | --- |
| Gas smell or carbon monoxide alarm | emergency | transfer |
| Fire, smoke or sparking | emergency | transfer |
| Active flooding | emergency | transfer |
| No heat | urgent | alert |
| Lockout | urgent | alert |
| Appliance or fixture | routine | next_day |
| Clogged sink or toilet | routine | next_day |
| Pests | routine | next_day |

```bash
BUSINESS_NAME=Cedar Court Apartments
BUSINESS_HOURS=mon-fri 09:00-17:00
FRONT_DESK_NUMBER=+12125550111
ON_CALL_NUMBER=+12125550100
MAINTENANCE_RULES=Gas smell or carbon monoxide alarm:emergency:transfer; No heat:urgent:alert; Pests:routine:next_day
```

### Work orders and ticket texts

Each report becomes a work order with a ticket number such as `WO-1001`, the unit, the category, the urgency, a description, the safety answers and a callback number. Phone numbers are checked as E.164, and a callback number that differs from the caller ID is read back before the ticket is logged. The ticket text goes out through the `work_order_confirmation` template once for each revision of a ticket, with an idempotency key built from the ticket number and the revision. A failed text never removes the ticket: the failure is saved on the work order, and the admin page shows it with a resend button.

### On-call alert and emergency transfer

The action `transfer` puts the call through to `ON_CALL_NUMBER` after one short safety line. The action `alert` leaves the call alone and texts the on-call number through the `work_order_alert` template. The action `next_day` leaves the ticket for the office. Without an on-call number an emergency goes to the front desk while the office is open, and is otherwise logged and flagged. A call that the assistant cannot carry on, for example because the language model failed, goes to the on-call number, or to the front desk when there is no on-call number. When the transfer does not connect, or the caller hangs up while it rings, the ticket stays logged and is flagged `needs_office`.

The agent record at Sent has to list the on-call number as a transfer target. `python -m receptionist.cli agent create` and `agent update` do that, and `doctor` warns when the agent lacks the target.

### Duplicate window

A second report from the same number for the same unit and category inside `DUPLICATE_WINDOW_MINUTES` (120 by default) is added to the open ticket. It makes no new ticket and no new text.

### Status updates

The admin page changes the status of a ticket to open, in progress, scheduled, resolved or cancelled. Each change starts a new revision and sends the `work_order_update` text once. A tenant without a valid phone number is skipped without an error, and a failed text is saved and can be sent again.

### A tenant sees only their own tickets

`check_my_request` takes no argument and reads the tickets of the number the tenant is calling from. No tool accepts a ticket number or a phone number, and a hidden number finds nothing.

### Office hours

`BUSINESS_HOURS` are the office hours. They decide when a caller who is not reporting a repair, for example about rent or leasing, can be put through to `FRONT_DESK_NUMBER`. Outside those hours the transfer tool refuses and the assistant takes the details. The message stays in the call transcript, and no separate message record exists.

### Admin page

The page lists work orders sorted by urgency and then newest first. Each row shows the ticket, unit, category, status, text status and a Needs the office badge. The detail dialog shows the description, the safety answers and the text history, and changes the status.

## Stack

| Layer | Choice |
| --- | --- |
| Runtime | Python 3.12, one asyncio loop for the web app and the Sent agent, or a Vercel Function that Sent dials for each call |
| Web | FastAPI and uvicorn, static HTML and plain JavaScript modules |
| Voice | `sentdm-voice-agents==0.2.0`, a text session with voice `emma` and language `en-US` |
| Messages | `sentdm==0.57.0` |
| Sent conformance harness | The harness in [sentdm/sent-dm-voice-protocol](https://github.com/sentdm/sent-dm-voice-protocol) (protocol 1.0.0, 17 scenarios) was run against an earlier version of this app in always on mode, with a made up key and no connection to Sent. The app connected, the harness accepted the handshake, and 1 scenario passed (the heartbeat). The other 16 failed at the first step that expects the fixed reply of the SDK's own conformance agent, such as `Hello from the conformance agent.` or the `echo` command, which a receptionist with its own greeting does not give. The frames the app sent passed the harness's schema checks, but that does not make the run a pass. The harness only listens for an agent that connects out and says that Sent dialing a `websocket_url` with a signed handshake is not covered, so the `/voice/ws` route could not be tested with it. The run was not repeated for the maintenance line. |
| Language model | Anthropic Messages API or any OpenAI compatible endpoint, over `httpx` |
| Storage | SQLAlchemy 2 on SQLite, or Postgres when `DATABASE_URL` is set. Serverless mode needs Postgres |
| Checks | Ruff, mypy strict, pytest (1220 tests, and 2 that run only on Postgres), a prose check, pip-audit, CodeQL |

## Prerequisites

- Python 3.12 or newer.
- A Sent account with phone calls enabled by Sent, at least one voice number and an SMS sender. See [docs/going-live.md](docs/going-live.md).
- A language model key.
- A public HTTPS address for the webhook. This is optional for a first try in always on mode, because the app connects out to Sent. The webhook adds the call events and the text statuses. Serverless mode needs a public address for the calls themselves, which Vercel gives to every deployment.

## Quick start

### Try it in your browser

A call from the admin page needs no phone, no carrier and no tunnel. The app connects out to Sent over a WebSocket, and the browser calls the voice number of the agent through the Sent voice client.

```bash
git clone https://github.com/sentdm-examples/ai-voice-receptionist.git
cd ai-voice-receptionist
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
```

1. Edit `.env` and set `SENT_DM_API_KEY`, `LLM_API_KEY` (with `LLM_PROVIDER` when the key is not an Anthropic key), `BUSINESS_NAME`, `ON_CALL_NUMBER`, `FRONT_DESK_NUMBER` and an `ADMIN_PASSWORD` of at least 10 characters.
2. Create the voice agent. The command saves `SENT_VOICE_AGENT_ID` to `.env`.

   ```bash
   python -m receptionist.cli agent create
   ```

3. Bind one of your voice numbers to the agent. `python -m receptionist.cli number list` shows the numbers of the account.

   ```bash
   python -m receptionist.cli number bind +12125550123
   ```

4. Start the app.

   ```bash
   python -m receptionist
   ```

5. Open http://localhost:8000, sign in with the admin password and click **Call** in the Call from your browser card. Allow the microphone when the browser asks.

The terminal prints `connected to voice.sent.dm` when the agent is ready. The card turns to Connected when the assistant picks up, and a call to a bound number can take up to an hour to follow a new binding. Run `python -m receptionist.cli doctor` to see the state of every part. The Browser call check says whether the number can take a call from the page.

#### What to expect on a browser call

- The call goes out as the voice number of the agent and to the same number, so the assistant answers it like any other call.
- Each call leg costs a few cents from the Sent balance. Sent refuses a call when the balance is zero or below.
- The page asks for the microphone. Browsers allow it on `localhost` and on HTTPS addresses only.
- The assistant hears short sentences best. Pause after each one.
- The work order is saved and listed on the page. The ticket text goes to the caller ID, which in this test is the voice number of the agent. That number cannot receive texts, so Sent reports the text as failed. A real caller gets the text on their own phone.
- Say that the problem is an emergency and the assistant starts a transfer to `ON_CALL_NUMBER`. In a browser call this dials that number for real, so use a number that you control.

### Add the webhook and the templates

The webhook is optional. It needs a public HTTPS address, such as a tunnel while you develop, and adds the call events and the text statuses to the admin page. The templates are needed for ticket texts.

```bash
python -m receptionist.cli templates
python -m receptionist.cli webhook register https://your-address.example.com
python -m receptionist.cli doctor
```

`templates` creates `work_order_confirmation`, `work_order_update` and `work_order_alert` and submits them for review. Texts that use a template are blocked until Sent approves it. `webhook register` saves `SENT_DM_WEBHOOK_SECRET` to `.env` with owner-only permissions. Restart the app after it.

### Take a real phone call

Once `doctor` shows that the number routes to the agent, call the voice number from any phone. The terminal prints lines such as these:

```text
INFO sentdm_voice_agents connected to voice.sent.dm
INFO receptionist Call call_... started from +1 *** *** 0100.
```

## Screenshots

The screenshots come from the running admin page with sample data for a fictional property company. Every name and phone number in them is fictional, and the page masks the numbers in its lists.

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/overview.png" alt="Admin dashboard with call counts, open work orders, emergencies, the readiness card and the work order list"></td>
    <td width="50%"><img src="docs/screenshots/work-orders.png" alt="The work order list with urgency, status, text delivery and a needs the office badge on each ticket"></td>
  </tr>
  <tr>
    <td align="center">The counts, the readiness card and the work orders show whether the line is working and what needs the office.</td>
    <td align="center">The work orders list shows the urgency, the status and whether the ticket text was delivered, with a badge when the office has to step in.</td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/screenshots/work-order-detail.png" alt="A work order dialog with the description, the safety answers, the status buttons and the text history"></td>
    <td width="50%"><img src="docs/screenshots/call-details.png" alt="Call details with a transcript of the conversation and the tool calls the assistant made"></td>
  </tr>
  <tr>
    <td align="center">A ticket shows its safety answers, its text history and the status buttons.</td>
    <td align="center">A call opens with its transcript, the tool calls and the events from Sent.</td>
  </tr>
</table>

To open the same page on your own machine, install the dev dependencies, build the sample database and start the app on it. Sign in with the password `preview-only`.

```bash
python scripts/seed_demo.py --db /tmp/demo.db
python scripts/seed_demo.py --db /tmp/demo.db --serve
```

The sample data is a fictional property company called Cedar Court Apartments with simulated calls and tickets of every urgency. The second command listens on port 8000 and takes `--port` to change it. The script refuses to overwrite an existing database file, so use a new path for each run.

## Behaviour

| Situation | What happens |
| --- | --- |
| Tenant reports a problem | The assistant asks the four safety questions, then the unit, the name and whether to text the ticket to the caller ID, and logs one work order. |
| Any safety answer is yes | The work order is an emergency and the call is put through to the on-call number after one short safety line. |
| Tenant dictates another mobile number | `report_issue` refuses to log until the digits were read back, then logs the ticket and texts that number. |
| Tenant reports the same problem again | The report joins the open ticket inside the duplicate window. No new ticket and no new text. |
| Tenant asks about a ticket | `check_my_request` reads the tickets of the caller ID only. |
| Tenant withholds the number | Tools that need it refuse, and the assistant takes the details for the office. |
| The request is not about maintenance | During office hours the assistant puts the call through to the front desk. Otherwise it says so kindly and takes a message in the transcript. |
| Caller corrects the last words | `said.correction` clears queued speech and the last utterance is answered again. |
| Caller talks over the assistant | Queued speech is cleared and a stale model answer is dropped. |
| Silence | The assistant asks once whether the caller is still there, then ends the call. |

Hours use the form `mon-fri 09:00-17:00; sat 09:00-13:00`. Daylight saving days are handled in the business time zone.

## Key integration points

Idempotent text, no pinned channel, template fallback (`receptionist/sms.py`, `receptionist/sentclient.py`): a ticket text is keyed on the ticket number and its revision, so a retry never sends it twice, and a resend after a failure gets a new key.

The agent record that Sent expects (`agent_body` in `receptionist/sentclient.py`) names a text session, voice `emma`, the tools `hangup` and `transfer`, the on-call number and the front desk as transfer targets, the on-call number as the fallback, and the call limits.

The signature check reuses the scheme of the webhook receivers repo: an HMAC over `id.timestamp.body`, both header families and a five minute window (`receptionist/verify.py`).

The handshake of a call that Sent dials is signed the same way, with the agent id, the timestamp and an empty body, and the key is the base64 decoded `signing_secret` of the agent (`receptionist/handshake.py`).

## Failure behavior

| What goes wrong | What the app does |
| --- | --- |
| The language model fails or times out | One apology, then a transfer to the on-call number, or to the front desk when there is none, or a goodbye and hangup when neither is set. |
| The model calls an unknown tool or sends bad arguments | The error goes back to the model as plain text and the call continues. |
| The ticket text fails | The ticket stays. The failure is saved on the work order, the tenant hears the ticket number, and the admin page shows the reason with a resend button. |
| The text is accepted but cannot be saved | The send counts as sent and the error is logged. |
| The caller hangs up while a ticket is logged | The ticket and its text finish, and nothing else is spoken. Nothing is logged if the tool had not started. |
| The on-call transfer does not connect | The ticket stays logged and is flagged `needs_office`. The assistant is told to say that the office has been told and to send the caller to 911 when anyone is in danger. |
| No one can take an emergency | With no on-call number and a closed office, the ticket is logged and flagged `needs_office`. |
| The Sent connection drops | The SDK reconnects and resumes the session. A session that cannot resume is marked `session_lost`. |
| The connection of a call that Sent dialled drops | The call is stored as `session_lost` and Sent follows the fallback of the agent, because that session cannot be resumed. |
| A call reaches the function limit | Sent ends the call at the call limit of the agent, which is below the function limit. A function that is cut off anyway leaves the call as `session_lost` or `shutdown`, and the webhook finishes it. |
| Sent refuses the connection | The status on the admin page says why, and the app retries every two minutes. |
| More calls than `MAX_CONCURRENT_CALLS` | The extra call hears a busy line and is transferred or ended. |
| A webhook is delivered twice or out of order | The event id is stored in the same transaction as its effect, and statuses never move backwards. |
| A webhook fails to process | The transaction rolls back, the app answers 500 and Sent delivers it again. |

## Security design

The webhook signature is checked in constant time over the raw body. The handshake of a call that Sent dials is signed too, and the app refuses it before the upgrade when the signature, the time, the agent or the event id is wrong. The admin page uses a signed `HttpOnly` cookie and a login lockout. The model never receives a full caller number, and no tool takes a phone number or a ticket number from the model. See [docs/security.md](docs/security.md).

## Configuration

Every setting is an environment variable, and [.env.example](.env.example) lists the same variables. A value in `.env` or in the environment overrides the default. An empty value counts as unset.

| Variable | Meaning |
| --- | --- |
| `SENT_DM_API_KEY` | The Sent API key. It authenticates the WebSocket and the REST calls. |
| `SENT_DM_WEBHOOK_SECRET` | The signing secret of the webhook. `webhook register` saves it. |
| `SENT_SANDBOX` | `true` makes Sent validate texts without delivering them. `false` by default. |
| `SENT_BASE_URL` | Optional: another base address for the Sent REST API. Empty uses the SDK default. |
| `SENT_VOICE_URL` | Optional: another address for the Sent voice service. Empty uses the SDK default. |
| `SENT_VOICE_AGENT_ID` | The voice agent that this app serves. `agent create` saves it. |
| `SENT_VOICE_AGENT_NAME` | Optional: the name of the agent that `agent create` makes. |
| `SENT_VOICE_SIGNING_SECRET` | `serve` mode: the signing secret of the agent, which Sent shows once. `agent create --websocket-url` saves it. |
| `VOICE_MODE` | `connect`, the default, or `serve`. In `serve` mode Sent dials this app and the app opens no connection. It is `serve` on Vercel unless set. |
| `VOICE_NAME`, `VOICE_LANGUAGE` | The voice of the assistant and its language. `emma` and `en-US` by default. |
| `PUBLIC_BASE_URL` | `serve` mode, optional: the public address of the app, so `doctor` can compare it with the `websocket_url` of the agent. |
| `BUSINESS_NAME` | The property company that the assistant speaks for, 2 to 40 characters. `Cedar Court Apartments` by default. Set your own, because tenants hear it. |
| `BUSINESS_TIMEZONE` | The time zone of the office hours. `America/New_York` by default. |
| `BUSINESS_HOURS` | The office hours, such as `mon-fri 09:00-17:00; sat 09:00-13:00`. |
| `CLOSED_DATES` | Comma separated dates when the office is closed, such as `2026-12-25`. |
| `DEFAULT_COUNTRY_CODE` | The country code for numbers that a caller says without one. `+1` by default. |
| `FRONT_DESK_NUMBER` | The E.164 number of the office, for requests that are not about maintenance and as the fallback when there is no on-call number. |
| `ON_CALL_NUMBER` | The E.164 number that emergencies are put through to and that urgent tickets are texted to. |
| `MAINTENANCE_RULES` | The triage rules, as `Category label:urgency:action` entries separated by semicolons. The sample defaults are in [Tenant rules](#tenant-rules). |
| `DUPLICATE_WINDOW_MINUTES` | How long a second report for the same unit and category joins the open ticket. 120 by default. |
| `GREETING` | Optional: the first sentence of the call. It should say that the caller is talking to an AI, and `doctor` warns when it does not. |
| `MAX_TURNS` | The most turns in one call. 40 by default. |
| `MAX_CALL_SECONDS` | The longest call. 600 in `connect` mode and 270 in `serve` mode when empty. |
| `MAX_CONCURRENT_CALLS` | The most calls at once for one instance. 5 by default. |
| `MAX_UTTERANCE_CHARS` | The longest caller utterance that is sent to the model. 500 by default. |
| `SILENCE_SECONDS` | How long a caller can be silent before the assistant asks if they are still there. 20 by default. |
| `FILLER_SECONDS` | How long the model can take before the assistant says "One moment." 4 by default. |
| `LLM_PROVIDER`, `LLM_API_KEY`, `LLM_MODEL`, `LLM_BASE_URL` | `anthropic` or `openai`, the key, the model and an optional compatible base URL. |
| `LLM_TIMEOUT_SECONDS`, `LLM_MAX_RETRIES` | The total time budget for one model answer and the retries for transient errors. 12 and 2 by default. |
| `TEMPLATE_WORK_ORDER`, `TEMPLATE_WORK_ORDER_UPDATE`, `TEMPLATE_WORK_ORDER_ALERT` | The names of the ticket text, the status update text and the on-call alert text. |
| `ADMIN_PASSWORD` | Locks the admin page. Without it the page is open and the app warns. |
| `TRUST_PROXY` | Set to `1` behind a proxy such as Vercel, so the login lockout and the secure cookie use the forwarded address. |
| `DATABASE_URL` | Postgres URL. SQLite in `data/` when empty. `POSTGRES_URL` and `POSTGRES_URL_NON_POOLING` are read when it is empty, and `postgres://` and `postgresql://` addresses with `?sslmode=require` work. |
| `POSTGRES_URL`, `POSTGRES_URL_NON_POOLING` | Fallbacks for `DATABASE_URL`, which Vercel sets when a Postgres database is connected. |
| `VERCEL`, `VERCEL_URL`, `VERCEL_PROJECT_PRODUCTION_URL`, `VERCEL_BRANCH_URL` | Set by Vercel itself. `VERCEL` makes `serve` the default mode, and the address variables tell the app and `doctor` which host names are its own. Do not set them by hand. |
| `HOST`, `PORT` | The address and port of the web server. `127.0.0.1` and `8000` by default, and `0.0.0.0` in the Docker image. |

## API

| Endpoint | Purpose |
| --- | --- |
| `POST /webhooks/sent` | Signed Sent events. |
| `GET /healthz` | Liveness. |
| `GET /` and `GET /login` | The admin page and its sign-in page. |
| `GET /sw.js` | The service worker of the voice client, served from the site root. |
| `WebSocket /voice/ws` | The call that Sent dials in serverless mode. Needs the signed handshake, and answers `401` before the upgrade when it fails. |
| `GET /api/config` | Public business name, time zone, sandbox flag, hours and front desk. |
| `GET /api/admin/session` | Whether the browser holds a valid admin session. |
| `POST /api/admin/login`, `POST /api/admin/logout` | Start and end the admin session. |
| `GET /api/admin/summary` | Counts: calls today, active calls, open work orders, open emergencies, tickets that need the office and failed texts. |
| `GET /api/admin/readiness` | The readiness checks. |
| `GET /api/admin/web-call` | Whether a browser call is possible, the number it calls and the reason when it is not. |
| `POST /api/admin/web-call/token` | A short-lived voice token as plain text for the browser, limited to 10 requests a minute. |
| `GET /api/admin/calls`, `GET /api/admin/calls/{id}` | Calls and one transcript, with the work orders of that call. |
| `GET /api/admin/work-orders`, `GET /api/admin/work-orders/{ticket}` | Work orders sorted by urgency and then newest, and one detail. |
| `POST /api/admin/work-orders/{ticket}/status` | Sets the status and sends the status update text. |
| `POST /api/admin/work-orders/{ticket}/resend-text` | Sends a failed ticket text again. |

```bash
curl -X POST http://localhost:8000/api/admin/login -H 'content-type: application/json' -d '{"password":"..."}' -c jar
curl -b jar http://localhost:8000/api/admin/work-orders
```

## Project layout

```text
ai-voice-receptionist/
├── app.py                         The entry point that Vercel loads, in serve mode
├── vercel.json                    Vercel function settings: duration and files to include
├── .vercelignore                  Files that Vercel does not upload
├── render.yaml                    Render blueprint
├── Dockerfile                     The image for Render or Docker
├── docker-entrypoint.sh           Starts the app in the container
├── pyproject.toml                 Package, dependencies and tool settings
├── .env.example                   Every setting with its default
├── receptionist/                  The app: engine, tools, rules, Sent clients, webhooks, admin API
│   ├── static/                    Admin page
│   │   ├── index.html             The dashboard with the work order list and dialog
│   │   ├── login.html             The sign-in page
│   │   ├── css/app.css            Styles
│   │   ├── js/                    Dashboard, calls, work orders, readiness and browser call modules
│   │   └── vendor/
│   │       └── sent-voice-client/ The pinned Sent voice client bundle, its licenses and sw.js
│   ├── templates/                 The three ticket text templates
│   ├── voice.py                   The connection that the app opens to Sent in always on mode
│   ├── voice_server.py            The /voice/ws route that Sent dials in serverless mode
│   ├── handshake.py               Handshake verification, replay guard and the websocket_url check
│   ├── vercel.py                  Builds the app for Vercel and explains a bad setting
│   ├── webcall.py                 Picks the number for a browser call and mints its token
│   ├── workorders.py              Work orders: tickets, duplicates, status changes, own number access
│   ├── schedule.py                Office hours, closed dates and the triage rules
│   └── prompt.txt                 The system prompt of the maintenance line
├── tests/                         pytest suite with a fake call, a fake model and stand-in servers
├── scripts/
│   ├── lint_prose.py              The prose check
│   └── seed_demo.py               Sample data and a demo server for the screenshots
└── docs/                          Features, security, going live, assets
```

## Deploying

### Always on: Render or Docker

In always on mode (`VOICE_MODE=connect`, the default) the app holds a WebSocket open to Sent, so it needs a process that keeps running. Render and Docker fit. A platform that stops the process between requests does not fit this mode. Use the serverless mode on [Vercel](#deploy-on-vercel) there.

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/sentdm-examples/ai-voice-receptionist)

```bash
docker build -t ai-voice-receptionist .
docker run --env-file .env -p 8000:8000 -v receptionist-data:/app/data ai-voice-receptionist
```

Go-live checklist: set `ADMIN_PASSWORD`, `BUSINESS_NAME` and `ON_CALL_NUMBER`, serve over HTTPS, use Postgres or a persistent disk, run one instance, register the webhook for the real domain, wait for the template approval, finish 10DLC for US numbers and rotate any key that leaked. Stopping the app closes the WebSocket with code 1000, so live calls follow the agent fallback.

## Deploy on Vercel

[![Deploy with Vercel](https://vercel.com/button)](https://vercel.com/new/clone?repository-url=https%3A%2F%2Fgithub.com%2Fsentdm-examples%2Fai-voice-receptionist&env=SENT_DM_API_KEY%2CLLM_API_KEY%2CADMIN_PASSWORD&envDescription=The%20Sent%20API%20key%2C%20a%20language%20model%20key%20and%20an%20admin%20password%20of%20at%20least%2010%20characters&envLink=https%3A%2F%2Fgithub.com%2Fsentdm-examples%2Fai-voice-receptionist%23configuration&project-name=ai-voice-receptionist&repository-name=ai-voice-receptionist)

Vercel runs the app as one Python function. For every call, Sent opens a WebSocket to `wss://YOUR-PROJECT.vercel.app/voice/ws`, and the function keeps it open until the call ends.

You need a Vercel account and a Sent account with calls enabled.

### 1. Deploy

Click the button and fill in the three values it asks for:

- `SENT_DM_API_KEY`
- `LLM_API_KEY`
- `ADMIN_PASSWORD`, at least 10 characters

The first deploy shows a 503 error that says `DATABASE_URL` is missing. That is expected, and the next step fixes it.

### 2. Add a database

Vercel keeps no files between requests, so the app stores its data in Postgres.

1. Open the **Storage** tab of the project.
2. Create a **Neon** Postgres database and connect it to the project.
3. Redeploy from the **Deployments** tab.

Vercel sets `DATABASE_URL` and `POSTGRES_URL` for you, and the app creates its tables on the first request. Pick the same region for the database and the function, so each query stays fast.

### 3. Create the agent

Run this on your own computer. First copy the production domain of your project: open **Settings**, then **Domains**, and copy the address that ends in `.vercel.app`. Use that address and not the link of a single deployment. Vercel protects those links with a sign-in page, and Sent cannot get past it.

```bash
git clone https://github.com/sentdm-examples/ai-voice-receptionist.git
cd ai-voice-receptionist
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
```

Open `.env` and set `SENT_DM_API_KEY`, `ON_CALL_NUMBER`, `FRONT_DESK_NUMBER` and your business details. Then create the agent:

```bash
python -m receptionist.cli agent create --websocket-url wss://YOUR-PROJECT.vercel.app/voice/ws
```

The command writes `SENT_VOICE_AGENT_ID` and `SENT_VOICE_SIGNING_SECRET` to `.env`. It never prints the secret, and Sent shows it only once. If you lose it, `python -m receptionist.cli agent rotate-secret` makes a new one.

### 4. Give Vercel the agent settings

In the project, open **Settings**, then **Environment Variables**. Add the variables below and redeploy.

| Variable | Value |
| --- | --- |
| `SENT_VOICE_AGENT_ID` | From `.env`. |
| `SENT_VOICE_SIGNING_SECRET` | From `.env`. |
| `TRUST_PROXY` | `1`. The login lockout and the secure cookie then use the address that Vercel forwards. |
| `ON_CALL_NUMBER`, `FRONT_DESK_NUMBER` | The numbers of the on-call person and the office, in the form `+12125550100`. |
| `BUSINESS_NAME`, `BUSINESS_TIMEZONE`, `BUSINESS_HOURS`, `MAINTENANCE_RULES`, `LLM_PROVIDER` | Your company, office hours, triage rules and model, as in `.env.example`. |
| `MAX_CALL_SECONDS` | Optional. Calls last 270 seconds when empty. |

You do not need to set `VOICE_MODE`. On Vercel it is `serve` automatically.

### 5. Bind a number

Send the calls of one of your voice numbers to the agent:

```bash
python -m receptionist.cli number bind +12125550123
```

### 6. Try it

Open the production address, sign in with the admin password and click **Call** in the Call from your browser card. A call to a new binding can take up to an hour to start routing.

### Optional: the webhook and the templates

The webhook adds Sent's call events and the status of each text to the call log. It also closes a call that the function limit cut off. The templates are needed for ticket texts.

```bash
python -m receptionist.cli templates
python -m receptionist.cli webhook register https://YOUR-PROJECT.vercel.app
```

The second command saves `SENT_DM_WEBHOOK_SECRET` to `.env`. Add it to the Vercel variables and redeploy.

### Optional: check the setup

Add `VOICE_MODE=serve` and `PUBLIC_BASE_URL=https://YOUR-PROJECT.vercel.app` to the local `.env`, then run:

```bash
python -m receptionist.cli doctor
```

The **Voice endpoint** check confirms that the secret is set and that the agent dials your address. It does not place a call. The readiness card on the deployed page runs the same check. Set `PUBLIC_BASE_URL` there only if you use a custom domain.

### Call length

A function stops after 300 seconds on the Hobby plan and after 800 seconds on Pro. `vercel.json` sets `maxDuration` to `max`, which is the limit of your plan. The app starts wrapping up the call 20 seconds before it.

A function that has been idle needs a moment to wake up. Sent gives up on a connection that is not accepted within 5 seconds, and the call then follows the agent's fallback number.

## Requirements

- Sent support must enable phone calls for the account (support@sent.dm). On an account without it, creating an agent works and connecting returns `403` ("voice is not enabled for the account"), which the app shows as `refused` on the admin page.
- A voice number with calls on, bound to the agent. Calls follow the binding within about an hour.
- Optional: a webhook subscribed to `call` and `message` events. Without it the call log and the text statuses stay empty.
- A language model key, for example an Anthropic key or any OpenAI compatible endpoint.
- An on-call number, an SMS sender, the three ticket templates approved, and US 10DLC registration for US delivery.

## What was tested

| Area | Result |
| --- | --- |
| Test suite | The tests run the conversation, the tools, the triage rules, the work orders, the admin routes, the webhooks and both connection modes with scripted stand-ins, on SQLite and, for the tests that need it, on Postgres. The last full run on SQLite passed 1220 tests, with 2 skipped because they need a Postgres server. The same suite passed 1222 tests on a local Postgres 14, and CI runs it on Postgres 17. |
| Maintenance line | Verified through the test suite, simulated scripted calls, and one live Vercel deployment on 2026-12-08. On that deployment the voice agent, the three templates (submitted, pending review) and the webhook were created on a Sent account. No real call has been placed to the maintenance line. A real transfer to an on-call phone, the delivery of a ticket text to a phone and the approval of the three templates have not been verified. |
| Earlier version, always on mode, real Sent account | A call placed from the admin page reached the agent, ran the tools and stored the transcript and the call events. This was done on an earlier version of this app with the same call path, not on the maintenance line. |
| Earlier version, serverless mode, real Sent account | Sent dialed the `/voice/ws` route through a tunnel. The handshake was accepted, the greeting was spoken, a tool ran and the call completed. This was also an earlier version with the same call path. |
| Earlier version, Vercel deployment | The app was deployed to a Vercel production domain with a Neon Postgres database. A signed WebSocket client played Sent: a wrong signature and a stale timestamp were refused with `401`, a valid handshake was accepted in under half a second, the assistant greeted the caller, and a spoken request was saved to the database and shown on the admin page. This was done on an earlier version of this app with the same call path. A call placed by Sent to the Vercel deployment itself was not checked. |
| Render and Docker | `render.yaml` passes Render's published schema, and the Docker image from the `Dockerfile` starts, answers `/healthz` and serves the admin page. A deployment on Render itself was not made. |
| Language model | An OpenAI compatible endpoint answered live, on an earlier version. The Anthropic client was tested against a local stand-in only. |
| Ticket text | A text sent to the voice number of the same account failed, which is expected because that number cannot receive texts. Delivery to a real phone was not checked. |

## FAQ

**Can I run it on Vercel?**

Yes. Set `VOICE_MODE=serve`, which is the default on Vercel, give the agent a `websocket_url` that points at `/voice/ws`, and add Postgres. Vercel Functions serve WebSockets on every plan. Each call is one WebSocket on one function instance, and nothing is kept in memory between calls. [Deploy on Vercel](#deploy-on-vercel) has the steps.

**What happens when a call is longer than the function limit?**

Vercel closes a connection when its function reaches the maximum duration, 300 seconds on Hobby and 800 on Pro. The app stays below it. The agent's call limit defaults to 270 seconds in serverless mode, so Sent ends the call with `max_duration` first, and the assistant starts to wrap up 20 seconds earlier: on the caller's next turn it says that the call reached its time limit and transfers, or says goodbye. On Pro, raise `MAX_CALL_SECONDS` up to 780 and run `agent update` so the agent has the same limit. If a function is cut off anyway, the call is stored as `session_lost` or `shutdown`, and Sent follows the fallback of the agent, because a connection that Sent opened cannot be resumed.

**Why does the agent say Sent dials this app?**

In serverless mode the app holds no connection to Sent, so there is nothing to show as connected. The admin page says Sent dials this app when the agent id and the signing secret are set, and says the agent is not running when one of them is missing. The Voice endpoint check in `doctor` and on the readiness card tests the same things and compares the address of the agent with the address of the app. The count of active calls comes from the call log.

**Can I use another language model?**

Yes. Set `LLM_PROVIDER=openai` and `LLM_BASE_URL` to any OpenAI compatible chat completions endpoint.

**Can I change what counts as an emergency?**

Edit `MAINTENANCE_RULES` for the categories and their actions. The four safety questions and the rule that any yes is an emergency are in code and have no setting, so a prompt change cannot remove them.

**What if no one is on call?**

Leave `ON_CALL_NUMBER` empty and `doctor` and the startup output warn about it. An emergency is then put through to the front desk while the office is open. When the office is closed, the ticket is logged and flagged `needs_office`, and the assistant tells the caller to dial 911 if anyone is in danger.

**Do I need a tunnel?**

Not to try always on mode, and not to deploy on Vercel. In always on mode the app opens the WebSocket to Sent itself, and the browser card talks to Sent through the app, so `localhost` is enough. Only the webhook needs a public address there. In serverless mode the deployment already has a public `https` address, which Sent dials. To try serverless mode on your own machine you would need a tunnel to port 8000, because Sent only dials public `wss` addresses.

**Why does a browser call fail with `callback_timeout`?**

The voice number has a callback URL, and Sent asks that address what to do with the call. When the address is dead or slow, the call fails with `callback_timeout`. The Browser call check in `doctor` and on the readiness card names the number. Bind a number without a callback URL, or remove the callback URL in the Sent dashboard.

**What does a browser call cost?**

A few cents for each call leg to a phone number, taken from the Sent balance. Sent refuses the call with `insufficient_balance` when the balance is zero or below.

**Why did the ticket text fail in my browser test?**

The browser call goes out as the voice number of the agent, so the app sees that number as the caller and sends the text to it. A voice number cannot receive texts, and Sent reports a routing error. The work order itself is saved. A caller on a real phone gets the text on their own number.

**Does it record calls?**

No. Sent cannot record a call that an agent answers, and the app stores only the transcript lines it sees.

**Can two instances run together?**

In always on mode, not yet: one instance holds the connection, and the in-process call limit is per instance. In serverless mode, yes. Every call is its own connection and any instance can take it. The active call count reads the call log, so every instance reports the same number. The replay guard for handshakes, the login lockout and the limit on browser call tokens live in the memory of one instance, so across instances they are a best effort. The call log also refuses a second call under a session id that already ran.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

MIT, see [LICENSE](LICENSE).
