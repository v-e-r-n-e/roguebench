# RogueBench key proxy

A Cloudflare Worker that holds the model providers' API keys and the backup bucket, so the
RogueBench server never does. The server holds one token, `ROGUEBENCH_KEY_PROXY_TOKEN`, which
works only against this Worker.

Live at `https://roguebench-keys.elliot-bonneville.workers.dev`.

## What a stolen server token can and can't do

It can make model calls RogueBench makes (chat completions, Anthropic messages, model lists),
up to `DAILY_MODEL_CALL_LIMIT` per UTC day, and add backups.

It can't read any provider key, call any other provider endpoint, read backups, overwrite a
snapshot, delete `latest.tar.gz`, or delete a snapshot younger than `MIN_DELETE_AGE_DAYS`. It
has no access to the Cloudflare account.

## Secrets

Stored as Worker secrets (encrypted; nobody can read them back once set):

- `PROXY_TOKEN`: the token RogueBench sends. At least 32 characters; the Worker refuses every
  request without one.
- `VENICE_API_KEY`, `OPENROUTER_API_KEY`, `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`,
  `GEMINI_API_KEY`, `FIREWORKS_API_KEY`

Run these from this folder. Each `secret put` prompts for the value without echoing it.

Rotate a provider key (make a new one in the provider's dashboard first):

```sh
npx wrangler@4.141.0 secret put OPENAI_API_KEY
```

Rotate the server token (the Worker and Railway must get the same value):

```sh
TOKEN=$(openssl rand -hex 32)
printf %s "$TOKEN" | npx wrangler@4.141.0 secret put PROXY_TOKEN
printf %s "$TOKEN" | railway variable set ROGUEBENCH_KEY_PROXY_TOKEN --stdin
unset TOKEN
```

## Deploy

```sh
npx wrangler@4.141.0 deploy
```

Change the daily cap or snapshot retention in `wrangler.jsonc` under `vars`, then deploy.
