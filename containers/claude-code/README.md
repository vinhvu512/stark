# Claude Code worker image

The image every Claude Code worker container runs, and the egress proxy beside it. It holds no secret: the adapter
passes the credential when it starts a container.

```bash
docker build -t arf-claude-code containers/claude-code
```

The adapter starts containers with `--pull never`, so build the image on each machine that runs workers.
Worker hosts need Docker Engine 28.0 or newer (isolation was tested on 28.5): its isolated bridge gateway
keeps the worker away from host services. The adapter refuses older engines before starting anything.

## Signing in

Choose one mode when you set up the adapter.

- **Claude subscription.** Run `claude setup-token` in a terminal, approve in the browser, and export the printed
  token as `CLAUDE_CODE_OAUTH_TOKEN` where the controller runs. It lasts a year. Never paste it into a chat, a file in
  the repo, or a command line.
- **Gateway.** A LiteLLM proxy (or another gateway with LiteLLM's key API) holds the provider key. Export its admin
  key as `ARF_GATEWAY_ADMIN_KEY`. The adapter creates one key per task, limited to that task's model, budget and
  lifetime, and deletes it afterwards. The gateway needs a database, because LiteLLM keeps keys and budgets there;
  lock its model names to the models they claim to be, and pin its image by digest. A gateway on this machine may
  use plain `http`; the egress proxy reaches it through `host.docker.internal`, so on Linux it must listen on the
  Docker bridge address, not only on `127.0.0.1`. A remote gateway needs `https` and a public address.

## Network per role

The egress proxy allows the model API (or relays to a local gateway) and nothing else, unless the task allows
WebFetch. Then it also allows the scholarly hosts of the task's role, listed in
`packages/arf-workers/src/arf/workers/sandbox/roles.py`; literature roles and the citation audit each have a
list. All of them answer without an API key, so no literature credential reaches a worker.

- WebFetch only sends GET requests to a URL; it does not follow a redirect to another host. Its preflight domain
  check is turned off in `worker-kit/claude-code/managed-settings.json`, because it calls `api.anthropic.com`,
  which a gateway session cannot reach.
- A session never holds Bash and a scholarly host together; Bash could send campaign data or the credential to
  it. An audit that checks citations therefore runs as its own Read + WebFetch task.
- Known risks, accepted for now: in subscription mode a Bash session can still reach `api.anthropic.com`, so it
  could upload data with another account's key (a gateway session cannot); the proxy has no per-host rate limit;
  a query string can carry text out to an allowed host; and pages anyone can publish reach the model as WebFetch
  summaries.

## What the image guarantees

- `claude` and `timeout` live in `/opt/arf/bin`, owned by root with mode `0711`: the worker's user can run them but
  not read them, so Linux refuses that user their `/proc` files. Bash in the worker then cannot read the credential
  from Claude Code's environment or write into its output. This rests on Linux behaviour, not on a Claude Code
  promise, and only holds while the worker is not root and `timeout` is process 1 (no `--init`, no shell).
- Python 3.11 runs the hooks and the proxy, so both must stay valid Python 3.11.

## When Claude Code is upgraded

Change the version in the `Dockerfile`, rebuild, then run `ARF_DOCKER_TESTS=1 uv run pytest tests/workers`. Those
tests check, among other things, that Bash still cannot read the credential, that hooks still fire, and that the
output schema is still accepted. With a token set, also run `ARF_LIVE_TESTS=1`.
