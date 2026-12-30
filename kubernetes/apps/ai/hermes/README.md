# Hermes

Hermes exposes two interfaces from the same persistent profile:

- Native Webapp: `https://hermes.codewalker.dev` (gateway port 9120).
- Hermes Dashboard: `https://hermes-dash.codewalker.dev` (port 9119).

Both are routed through `envoy-internal`, so they are reachable only on the LAN.

The single application container runs the gateway and Dashboard under the image's
s6 supervisor. `gateway run` starts the gateway, which serves the Webapp;
`HERMES_DASHBOARD=true` enables the separate Dashboard process on port 9119.

Connect Hermes Desktop to `https://hermes.codewalker.dev` and sign in through authentik.
This endpoint uses the gateway's live session authority. The standalone Dashboard
retains maintenance operations that require exclusive database access and can be
refused while the gateway owns the profile, even when both processes share a container.

## Image and authentication

The backend and Dashboard run the released `docker.io/nousresearch/hermes-agent`
image pinned by tag and digest in `app/helmrelease.yaml`; Renovate proposes updates.
The image includes the prebuilt Webapp and confidential OIDC support.

Both interfaces sign in through authentik's `hermes` application
(`https://authentik.codewalker.dev/application/o/hermes/`), sharing one
confidential client and using `/auth/callback` on their respective hostnames. The
provider and application are declared in `app/authentikapplication.yaml` and created
by `security/authentik-operator`, which writes the client ID and secret to the
`hermes-oauth` Secret as `HERMES_DASHBOARD_OIDC_CLIENT_ID` and
`HERMES_DASHBOARD_OIDC_CLIENT_SECRET`. These environment variables take precedence
over the overlay's placeholder `client_id`. Who may sign in is decided by the
resource's `groupBindings` (`Codewalker Admins`). Every admitted account has full agent access.

The Hermes session is the authentik ID token, so it ends when that token expires
unless authentik also issued a refresh token. The overlay requests the
`offline_access` scope for this; the provider must also list the
`offline_access` scope in `app/authentikapplication.yaml`, or authentik silently omits the refresh
token and users are signed out at every ID-token expiry.

## Configuration ownership

`app/resources/config.yaml` is a read-only managed overlay mounted at
`/etc/hermes/config.yaml` (Hermes' supported path). It pins the Webapp and
Dashboard addresses, authentik OIDC, the gateway topology, secret redaction, the
local terminal backend (passing `FIRECRAWL_API_URL` and `SEARXNG_URL` through to
terminal sessions), a five-minute clarify-question timeout, and disables shared
telemetry. It sets `agent.tool_use_enforcement: false`, which removes the
"Following through" system prompt block (upstream
[#179374](https://github.com/NousResearch/hermes-agent/issues/179374)). Use the
boolean, not a model list. It pins `web_search` to SearXNG and `web_extract` to the in-cluster
Firecrawl API. Managed values take precedence over each profile's settings.

Profile configuration, `.env`, and `SOUL.md` live on the PVC. The deployment
does not seed or rewrite profile files at startup. Hermes' per-profile command
secret source reads the Agent Gateway key from a read-only Kubernetes Secret mount and
supplies the SearXNG URL. The pod exposes the existing shared mise install and
shims through `PATH` and reuses the existing workspace on the PVC.

The overlay does not set `terminal.cwd`. Each profile sets its own start
directory in its `config.yaml`: `/opt/data/workspace` for `default`, and
`/opt/data/profiles/<name>/workspace` for a named profile. A profile then does
not start in the project files of a different profile. Hermes refuses
`hermes config set` for a key that the overlay manages, so do not add
`terminal.cwd` to the overlay again.

Hermes resolves secret sources and external skill directories from each profile's
raw `config.yaml`, bypassing the machine-level overlay. `hermes doctor` likewise
validates `model.provider` against the profile's raw `providers` section only. These settings must be
owned exclusively by the profile: declaring them in `/etc/hermes/config.yaml`
causes every Dashboard config save to strip them from the profile, even though
their runtime readers cannot inherit the managed values. Keep `secrets.command`,
`skills.external_dirs` and `providers` out of the overlay.

For each profile that needs Agent Gateway credentials and the shared toolkit, merge the
following into `/opt/data/profiles/<name>/config.yaml` (or `/opt/data/config.yaml`
for the default profile). Preserve sibling settings such as `skills.disabled`,
other secret sources, and all unrelated preferences. This contains only a helper
declaration, never the resolved credential:

```yaml
model:
  base_url: http://agentgateway.ai.svc.cluster.local:8080/v1
  provider: agentgateway

providers:
  agentgateway:
    api: http://agentgateway.ai.svc.cluster.local:8080/v1
    discover_models: true
    key_env: AGENTGATEWAY_API_KEY
    name: Agent Gateway

secrets:
  command:
    enabled: true
    command: |
      set -eu
      printf 'AGENTGATEWAY_API_KEY='
      /bin/cat /mnt/secrets/agentgateway/key
      printf '\nSEARXNG_URL=http://searxng-app.selfhosted.svc.cluster.local:8080\n'
    helper_timeout_seconds: 3
    override_existing: true

skills:
  external_dirs:
    - /opt/data/shared/skills
```

After changing a profile, restart the gateway so it rebuilds profile credential
scopes and MCP connections. To confirm a profile kept these settings, save an
unrelated preference in the Dashboard and check they are still in its file. Never
print the helper output when checking credential availability.

## Shared forge toolkit and workspace

The Forge Toolkit is already installed on the persistent PVC under
`/opt/data/shared/`. Pod restarts reuse the existing files; profiles load
`/opt/data/shared/skills` through their own `skills.external_dirs` setting as
described above. Configure this explicitly for each new profile that needs it.

Repository identifiers always use `HOST/OWNER/REPO`. The `forge-repos` skill
guides discovery; `forge-git repo path` resolves the canonical path and
`forge-git repo ensure` reuses a matching checkout or clones a missing one under
`/opt/data/workspace/repos/<host>/<owner>/<repo>`. Existing remotes are checked;
the helper does not reset or update an existing checkout.

`hermes-forgejo` is the source of the
`/mnt/secrets/forges/forgejo/git.codewalker.dev` credential, mounted read-only
(1Password `forgejo` item, `c3po_token`). The token belongs to the `C3PO`
Forgejo account. That account is not a site admin; its repository access comes
from membership in the `starforge` org's `bots` team. The token needs repository
and issue write access so Hermes can push branches, open pull requests, and
comment and react on them.
konflate and kritika still post as `lab-assistant`; do not reuse that account
for Hermes. `forge-auth` selects a
CLI by both provider and hostname, while Git's shared global config uses
`git-credential-forge` and disables synthesized identities. `forge-git` resolves
commit identity from the authenticated account API or an operator-supplied
`/opt/data/shared/forge-identities.json`. That optional file is deliberately
not created or populated by GitOps. Never put credentials in it or in GitOps.

To add another forge, create an ExternalSecret only after its credential exists,
mount the Secret read-only at
`/mnt/secrets/forges/<provider>` with its key named for the forge hostname, and
add the hostname/provider pair to the persistent host mapping. Add only the
required egress for that forge to the network policy, preserving the existing
Forgejo rule. Review the provider's documented CLI and API endpoints before
enabling it. Do not put tokens in the host mapping or CLI configuration. The
existing mise tools and Forge Toolkit files are operator-maintained on the PVC
and are not refreshed by pod startup. Git and Python remain available from the
Hermes image and mise shims on `PATH`.

## Upgrades

The `config-migrate` init container runs the image's configuration migration
before s6 starts. The image's own boot hook calls it through `s6-setuidgid`,
which fails as non-root. The PVC is snapshotted by kopiur (`components/kopiur/backup`).
Before a major image upgrade, confirm a recent usable snapshot: an upgrade can
migrate configuration or session databases.

After an upgrade, check that:

1. `config-migrate` completes and the gateway heartbeat stays fresh (the probes
   require `/opt/data/cron/ticker_heartbeat` to be under five minutes old).
2. The Webapp and Dashboard require sign-in, a permitted authentik account
   completes each flow, and an account not admitted by the `hermes`
   application cannot obtain access.
3. The Webapp lists the intended profiles and can create a chat, stream a reply,
   and continue it after a browser reload.

Reverting the image through Git does not undo persistent database migrations. If
the older image cannot read migrated state, restore a verified PVC snapshot with
an explicitly approved recovery procedure; do not delete or overwrite the PVC as
a routine rollback step.
