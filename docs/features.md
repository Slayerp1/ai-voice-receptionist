# Features

## Two ways to connect

- Always on (`VOICE_MODE=connect`): the app connects out to Sent and holds one WebSocket. It runs on Render, in Docker or on any machine.
- Serverless (`VOICE_MODE=serve`): Sent opens one WebSocket to `/voice/ws` for each call. The app runs on Vercel, keeps nothing in memory between calls and needs Postgres.
- Both share the conversation engine, the tools, the call log, the admin page and the webhook, so a call produces the same transcript, work orders and ticket text either way.

## Calls

- The assistant greets the tenant with the property company name, says that it is an AI and answers in the voice `emma`, language `en-US`.
- It asks four safety questions first: a gas smell, a carbon monoxide alarm, water near outlets or the breaker box, fire, smoke or sparking.
- It takes the unit, the name and a description, and logs one work order with a ticket number such as `WO-1001`.
- It texts the ticket to the caller ID, or to a mobile number that the tenant dictates. The number is checked as E.164 and read back digit by digit before the ticket is logged.
- It tells a tenant the state of their own tickets.
- It puts an emergency through to the on-call number, sends other requests to the front desk during office hours, and hangs up politely after a goodbye.
- It handles `said.correction`, interruptions, empty speech, very long utterances, silence, a turn limit and a call length limit.
- It says "One moment." when the model takes longer than `FILLER_SECONDS`.
- Several calls run at the same time with separate state, up to `MAX_CONCURRENT_CALLS`.

## Rules in code

- Any yes to a safety question forces an emergency and the transfer to `ON_CALL_NUMBER`, whatever category or urgency the model chose. `report_issue` refuses a report that lacks one of the four answers as a real true or false.
- The triage rules are one setting, `MAINTENANCE_RULES`, written as `Category label:urgency:action` entries separated by semicolons. The urgency is `emergency`, `urgent` or `routine`. The action is `transfer`, `alert` or `next_day`, and an emergency always transfers. A malformed entry stops the app at startup and the error names it.
- An urgent rule with the action `alert` texts the on-call number through the `work_order_alert` template and leaves the call alone. A routine rule with `next_day` leaves the ticket for the office.
- If the transfer does not connect, or the caller hangs up while it rings, the ticket stays and is flagged `needs_office`.
- A second report from the same number for the same unit and category inside `DUPLICATE_WINDOW_MINUTES` joins the open ticket and makes no new text.
- A tenant can look up only the tickets of the number they call from. No tool accepts a ticket number or a phone number.
- Ticket texts use the `work_order_confirmation`, `work_order_update` and `work_order_alert` templates, once for each revision of a ticket. A failed text is saved on the work order and can be sent again.
- Opening hours per weekday with several windows and closed dates decide when a request that is not about maintenance can go to the front desk. Daylight saving days are handled in the business time zone.
- Names are limited to 2 to 30 letters with spaces, hyphens, apostrophes and periods.
- A call can send at most three texts.

## Language model

- One small protocol in `receptionist/llm.py`: messages in, text and tool calls out.
- Anthropic Messages API and OpenAI compatible chat completions, over `httpx`, with a total time budget, retries for transient errors and plain error kinds.
- Tools: `report_issue`, `check_my_request`, `transfer_to_front_desk` (office hours only) and `end_call`.

## Admin page

- Counts, a readiness card, calls with transcripts and events, and work orders sorted by urgency and then newest. Each row shows the ticket, unit, category, status, text status and a Needs the office badge.
- The work order dialog shows the description, the safety answers and the text history, changes the status (open, in progress, scheduled, resolved, cancelled) and resends a failed text. Each status change sends the update text once.
- In serverless mode the count of active calls comes from the call log, and the agent status says that Sent dials this app.
- A Call from your browser card places a call to the assistant with the computer microphone. The API key stays on the server, which mints a short-lived token for each call.
- Numbers are masked in lists and shown in full only in the detail dialogs.

## Command line

`agent create|update|show|delete|rotate-secret` (with `--websocket-url` for an agent that Sent dials and `--connect` to make an agent dial in again), `number list|bind|unbind`, `webhook register|test`, `templates`, `chat`, `doctor` and `run`.

## What is verified

See [What was tested](../README.md#what-was-tested) in the README. The maintenance line has been verified through the test suite, simulated scripted calls and one live Vercel deployment where the agent, the templates and the webhook were created. No real call has been placed.
