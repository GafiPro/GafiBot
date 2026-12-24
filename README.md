# GafiBot

GafiBot is a conversational AI assistant for Discord. The owner must explicitly select the only channel allowed to send user prompts to Gemini; without a channel configured, direct AI requests are blocked. In that channel, mention the bot or reply to one of its messages to chat.

## Current implementation

- Responds to direct mentions and replies to its own messages only in the explicitly selected AI channel.
- Optional, rare AI interjections in one administrator-selected channel per server, behind a local 0.7% random gate.
- Uses Google's official Google Gen AI Python SDK and the Gemini Interactions API.
- Keeps conversation context locally in SQLite, separated by server, channel and user.
- Encrypts saved conversation text and approved GIF URLs with authenticated Fernet encryption before writing them to SQLite.
- Sends Gemini interactions with server-side interaction storage disabled.
- Retries temporary Gemini failures up to three times per model, with 2-second and 5-second backoff delays.
- Automatically falls back to configured stable text models after temporary outages, exhausted quotas or unavailable models.
- Remembers the active fallback and models that exhausted quota or became unavailable in `data/.gemini-provider-state.json`; the preferred model and daily exclusions reset at midnight Pacific Time.
- English is the only supported response language, regardless of the user's input language.
- Includes slash commands for asking, explaining, translating, summarising, brainstorming, quizzes, coding help, rewriting and simple random utilities.
- Supports personal personality preferences; language selection is fixed to English.
- Requires the one configured bot owner to select the only channel allowed to send user prompts to Gemini; without a configured channel, AI requests fail closed.
- Restricts every administrative slash command to the Discord application owner, resolved automatically from Discord; server administrators are not automatically allowed.
- Includes per-user, per-server and rolling 30-day request limits.
- Has input checks, strict provider safety thresholds, output checks and mention neutralisation.
- Expires conversation context and periodically deletes expired records.
- Includes Docker deployment and GitHub Actions quality checks.

This is an initial production-minded foundation, not a claim that every feature from the long-term product brief has already been implemented. See **Known limitations** below.

## Requirements

- Python 3.12+
- A Discord application and bot token.
- A Gemini Developer API key.
- A hosting platform that supports persistent storage for the SQLite database and provider state file.

## 1. Create the Discord application

1. Open the Discord Developer Portal and create an application.
2. Add a Bot user and copy its token.
3. Under Bot settings, enable the privileged **Message Content Intent**. GafiBot needs it for direct mentions/replies and to inspect eligible messages in the one explicitly configured chatroom channel. Without access to this privileged intent, normal chatroom messages will not be available to the bot. Review Discord's current privileged-intent requirements for your application's size and verification status.
4. Under OAuth2 URL Generator, select the **bot** and **applications.commands** scopes.
5. Give it only the permissions it needs: View Channels, Send Messages, Read Message History and Use Application Commands.
6. Invite it to your server.

Do not share the bot token with anyone. If it is ever exposed, reset it in the Developer Portal.

## 2. Configure Gemini

Create a Gemini API key in Google AI Studio. The configured model is selectable through the environment variable **GEMINI_MODEL**. The initial default is **gemini-4-hydrogen** based on current provider guidance, but model names, access, capacity and quotas can change. Confirm the model is listed and enabled for your own Gemini API project before using it. You can set another available model in the host's environment variables without changing the source code.

The official Python package is **google-genai**. GafiBot uses the Interactions API and sets **store=False** so it does not rely on provider-side conversation state. The bot keeps only the configured local context.

The default fallback chain is **gemini-3.8-flash**, then **gemini-3.5-flash-lite**. Override it with a comma-separated **GEMINI_FALLBACK_MODELS** value. Set that value to `none` to disable fallback. Check model access and pricing for the API project before using a fallback chain, because a different model can have different availability and rates.

## 3. Local installation

Clone the repository and create a virtual environment.

~~~bash
git clone https://github.com/GafiPro/GafiBot.git
cd GafiBot
python -m venv .venv
~~~

Activate the environment:

Windows PowerShell:

~~~powershell
.venv\Scripts\Activate.ps1
~~~

macOS / Linux:

~~~bash
source .venv/bin/activate
~~~

Install the project:

~~~bash
python -m pip install -e ".[dev]"
~~~

Copy **.env.example** to **.env** and provide **BOT_TOKEN** and **GEMINI_API_KEY**. The database encryption key is generated and stored automatically inside the persistent data folder. Administrative commands are restricted to the Discord application owner, detected automatically from Discord. Never commit the real `.env` file. It is ignored by Git.

~~~bash
python -m gafibot.main
~~~

## 4. Environment configuration

| Variable | Purpose | Default |
|---|---|---|
| BOT_TOKEN (or DISCORD_TOKEN) | Discord bot token; Bothosting's built-in token field is supported | Required |
| GEMINI_API_KEY | Gemini API key | Required for AI |
| GEMINI_MODEL | Primary model ID | gemini-4-hydrogen |
| GEMINI_FALLBACK_MODELS | Comma-separated fallback model IDs; `none` disables fallback | gemini-3.8-flash, gemini-3.5-flash-lite |
| AI_ENABLED | Global AI feature switch | true |
| ALLOW_API_CALLS | Optional override for Gemini requests | Enabled automatically when GEMINI_API_KEY is set; can be set to false |
| DATABASE_PATH | SQLite database location | data/gafibot.sqlite3 |
| MAX_INPUT_CHARS | Maximum accepted prompt length | 5000 |
| MAX_OUTPUT_TOKENS | Maximum model output tokens | 700 |
| MAX_CONTEXT_MESSAGES | Recent messages retained per conversation | 10 |
| CONTEXT_TTL_HOURS | Conversation context retention | 24 |
| USER_COOLDOWN_SECONDS | Cooldown per Discord user | 5 |
| MAX_USER_REQUESTS_PER_DAY | Daily per-user request cap | 25 |
| MAX_GUILD_REQUESTS_PER_DAY | Daily per-server request cap | 200 |
| MAX_MONTHLY_REQUESTS | Global rolling 30-day request cap | 1000 |
| MAX_CONCURRENT_REQUESTS | Maximum simultaneous AI requests | 3 |
| CHATROOM_REPLY_CHANCE | Local probability gate for each eligible chatroom message (0–0.02) | 0.007 |
| CHATROOM_GLOBAL_COOLDOWN_SECONDS | Minimum gap between chatroom AI checks in one server | 180 |
| CHATROOM_USER_COOLDOWN_SECONDS | Minimum gap between chatroom checks caused by the same user | 900 |
| CHATROOM_MAX_CHECKS_PER_HOUR | Maximum chatroom AI checks per server per rolling hour | 4 |
| CHATROOM_MAX_CHECKS_PER_DAY | Maximum chatroom AI checks per server per rolling 24 hours | 12 |
| CHATROOM_CONTEXT_MESSAGES | Maximum recent eligible chatroom messages held in RAM | 8 |
| CHATROOM_CONTEXT_TTL_SECONDS | Maximum age of chatroom context in RAM | 120 |
| CHATROOM_MAX_MESSAGE_CHARS | Maximum characters accepted from one chatroom message | 600 |
| LOG_LEVEL | Logging verbosity | INFO |

### Gemini retries and fallback

- HTTP 5xx, request timeouts and connection failures are retried up to three times per model: immediately, then after 2 seconds and 5 seconds.
- HTTP 429 marks that model as quota-limited for the current Pacific-time day and moves to the next configured model.
- HTTP 404 (or an explicit unsupported-model response) marks that model unavailable for the current Pacific-time day and moves to the next configured model.
- Authentication/permission failures (HTTP 401/403) and malformed requests stop immediately; trying other models would not fix a bad key or invalid request.
- A successful fallback becomes the active model for subsequent requests. The active model and daily exclusions are saved in `data/.gemini-provider-state.json`.
- At midnight Pacific Time, the preferred model is restored and daily exclusions are cleared. Keep the `data` directory persistent to retain this state across restarts.

The `/owner_status` command shows the preferred model, active model and any models skipped until the next daily reset.

### Cost and quota safety

When **GEMINI_API_KEY** is supplied, Gemini requests are enabled automatically. Set **ALLOW_API_CALLS=false** to disable them.

The application cannot reliably infer whether a Google API key is on a free quota or a billable tier. A configured key permits requests; it is not proof that requests will be free. Check the key's quota and billing settings with the account owner before using it.

The request caps reduce accidental overuse, but they are not a monetary USD spending cap and do not replace checking current provider pricing, quotas and billing settings. Do not enable billable usage without understanding those settings.

Fallback model IDs must be selected and tested by the operator. GafiBot does not invent model IDs, create new provider accounts, purchase credits or bypass exhausted quotas.

## 5. Hosting and secrets

For production, do not upload .env to the host or repository. Add **BOT_TOKEN** using the host's built-in Discord bot token field and add **GEMINI_API_KEY** as a private environment variable/Secret.

The application accepts Bothosting's `BOT_TOKEN` directly; local setups may use `DISCORD_TOKEN`. Neither credential is stored in SQLite.

GafiBot creates a random encryption key automatically and stores it in `data/.gafibot-encryption-key`, beside the SQLite database. Gemini fallback state is stored separately in `data/.gemini-provider-state.json`; it contains model names and daily fallback state, never the API key. This keeps manual setup to the two provider credentials while preserving encryption of saved conversation text and approved GIF URLs. Keep the data folder persistent and include the key file in private backups. If the host deletes that file while retaining the database, encrypted conversation text cannot be recovered. Server, channel and user IDs, configuration, labels and timestamps remain ordinary SQLite metadata.

Important hosting limitation: a cloud platform that controls the VM can potentially inspect its memory, running processes or environment. Private Secrets reduce accidental exposure in dashboards and logs, while database field encryption protects copied database files; neither makes credentials invisible to the infrastructure provider while the bot is running. Use a provider you trust, restrict account access and enable multi-factor authentication.

Use a persistent volume mounted at **/app/data**. If the host's filesystem is ephemeral, configure external backups before deploying.

### Recommended free 24/7 host: Oracle Cloud Always Free

The most suitable free option for this Gateway-connected Discord bot is an Oracle Cloud Infrastructure Always Free Linux VM. The Always Free Ampere A1 allowance is equivalent to up to 2 OCPUs and 12 GB of RAM, with the VM and boot volume created in the tenancy's home region. Availability is not guaranteed: a region can temporarily have no free capacity.

Oracle may reclaim Always Free compute instances that meet its published idle criteria over a seven-day period. A quiet Discord bot can have very low resource use, so this is not an uptime guarantee. Treat it as a free hobby host that can occasionally go offline, not a production SLA.

Suggested setup:

1. Create an Always Free-eligible A1 VM in the home region, using an Ubuntu or other supported Linux image. Confirm the shape and boot volume are marked **Always Free** before creating resources.
2. Restrict inbound network access to SSH from your own network where possible. GafiBot connects out to Discord and Gemini; it does not need a public application port.
3. Install Docker Engine and the Docker Compose plugin using their official installation instructions.
4. Clone the development branch: `git clone --branch develop https://github.com/GafiPro/GafiBot.git`.
5. Set `BOT_TOKEN` and `GEMINI_API_KEY` as private environment values. The application creates its own database encryption key and detects the Discord application owner automatically.
6. Start the hardened Compose service with `docker compose up -d --build` and check `docker compose logs -f gafibot`.

Do not create paid resources, larger boot volumes or extra services unless you have checked their price first. Free capacity and account-verification requirements can vary.

## 6. Docker deployment

Build the image:

~~~bash
docker build -t gafibot .
~~~

Run it with a local .env file and persistent data folder:

~~~bash
docker run -d \
  --name gafibot \
  --restart unless-stopped \
  --env-file .env \
  -v "$(pwd)/data:/app/data" \
  gafibot
~~~

On Windows, use an equivalent persistent volume path supported by Docker Desktop.

## 7. Discord commands

### General

- **/help** — command guide.
- **/ask** — ask without mentioning the bot.
- **/reset** — clear the current user/channel conversation.
- **/forget** — delete the user's stored context and preferences.
- **/privacy** — explain data handling.
- **/status** — show basic service configuration.
- **/personality** — choose a response style.
- **/language** — confirm that English is the only supported response language.

### AI utilities

- **/explain**
- **/translate** — translate text into English only.
- **/summarize**
- **/brainstorm**
- **/quiz**
- **/code**
- **/rewrite**
- **/joke**

### Fun utilities

- **/coinflip**
- **/roll**
- **/random**

### Server administration

Every command in this section is restricted to the Discord application owner reported by Discord. A server administrator with a different account is denied; no owner ID needs to be configured manually.

- **/ai_toggle** — enable or disable AI replies in the server.
- **/ai_channel** — select the only text channel allowed to send user messages to Gemini. Clearing the setting disables direct AI requests; it does not open all channels.
- **/ai_usage** — show request counts for the server.
- **/chatroom** — select the single channel where rare unsolicited interjections are allowed.
- **/chatroom_off** — disable spontaneous interjections for the server.
- **/chatroom_status** — inspect the chatroom settings and current availability.
- **/chatroom_gif_add**, **/chatroom_gif_remove**, **/chatroom_gif_list** — manage the server's manually approved GIF library.

The **/owner_status** command uses the same application-owner restriction. Discord supplies the owner information automatically when the bot logs in.

## 8. Safety and privacy

### Optional chatroom interjections

The feature is off until the bot owner selects a channel with **/chatroom**. It only inspects regular messages in that one channel; other channels are ignored by the chatroom handler. The local random gate defaults to **0.7% per eligible message** and is checked before any AI call. Further server/user cooldowns and hourly/daily quotas apply. If the judge does not find a clearly safe, funny and relevant moment, it returns silence.

Recent eligible messages are kept temporarily in RAM (8 messages / 120 seconds by default), not in the SQLite conversation table. The buffer is cleared when attachments, mentions, commands, URLs, sensitive content or direct bot interactions break conversational continuity. After a successful random gate and quota checks, that short context may be sent to Gemini for the decision. For anti-spam limits, GafiBot stores only server ID, user ID and event timestamp in SQLite; these event records are purged after 48 hours and contain no message text. **/forget** deletes a user's ambient event records as well as their saved conversation data.

Only the bot owner can add manually approved direct HTTPS GIF URLs from the documented host allowlist. The model chooses a label; it cannot invent a URL or search the web for a GIF.

GafiBot applies several layers:

1. Local checks reject a small set of clearly explicit requests and common attempts to reveal secrets or override system rules.
2. Gemini Interactions requests use strict safety thresholds for hate speech, harassment, sexually explicit content and dangerous content.
3. Generated text receives an additional local output check.
4. Discord mentions in generated answers are neutralised so the model cannot ping users, roles, @everyone or @here.
5. Conversation context is stored per guild, channel and user, and only messages explicitly directed to the bot are retained.
6. Context expires after the configured TTL and is deleted by the hourly cleanup task.
7. Users can run **/reset** or **/forget** to remove their stored context.
8. Conversation text and approved GIF URLs are encrypted at rest using a key generated automatically in the persistent data folder. Discord IDs, channel/server configuration and usage timestamps are not encrypted.

Automated moderation is not perfect and should not be treated as a substitute for human moderation or Discord's own safety tools. Do not use the bot to process highly sensitive personal information.

The privacy command describes the current implementation; update it if the data model or retention settings change. All bot-generated messages, commands, safety notices and spontaneous chatroom text are in English. Existing saved language preferences are migrated to English when the bot starts.

## 9. Backups and moving hosts

Keep the SQLite file in the persistent data directory. Before moving hosts:

1. Stop the bot cleanly.
2. Back up the database file and verify that the backup exists.
3. Configure the new host's private Secrets with the same credential values.
4. Mount persistent storage at the configured database path.
5. Start the new deployment and verify Discord connection, slash commands and conversation behaviour.
6. Only remove the old deployment after the new one has been verified.

A host suspending or terminating an expired plan will take the bot offline. GafiBot cannot bypass that restriction; persistent storage and a portable Docker image make migration and recovery easier.

## 10. Development and tests

Install development dependencies:

~~~bash
python -m pip install -e ".[dev]"
~~~

Run checks:

~~~bash
ruff check .
pytest -q
pip-audit --skip-editable
~~~

GitHub Actions runs linting, tests and third-party dependency auditing on pushes and pull requests to main and develop.

## Known limitations in this initial version

- Gemini is the only implemented provider. The provider layer is isolated so other adapters can be added later.
- Fallback model access varies by API project; the defaults are `gemini-3.8-flash` and `gemini-3.5-flash-lite`, and operators should confirm both are enabled for their project.
- Request counters are protective request limits, not provider billing telemetry or a dollar-denominated budget.
- There is no web dashboard, image understanding, stored feedback system or automated moderation queue yet.
- Local moderation checks are intentionally limited; the provider's safety filters are an additional layer, not a guarantee of perfect classification.
- English is the only supported response language. The /translate utility always translates into English; there are no other language settings.
- The initial deployment uses SQLite and is intended for a single bot process. For multiple replicas, migrate to a shared database and distributed rate limiting first.
- Database field encryption protects stored conversation text and approved GIF URLs, not every SQLite column, the VM filesystem, process memory or the host's view of runtime secrets.
- Oracle Always Free may reclaim instances that meet its published idle criteria; automatic container restart cannot recover a reclaimed VM.
- Tests use local fakes and do not prove that a real Discord token, Gemini API key, selected model or particular host configuration works.

## Official documentation

- Discord Developer Portal: https://discord.com/developers/docs
- discord.py documentation: https://discordpy.readthedocs.io/
- Google Gen AI Python SDK: https://googleapis.github.io/python-genai/
- Gemini API safety settings: https://ai.google.dev/gemini-api/docs/safety-settings
