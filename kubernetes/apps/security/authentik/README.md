# authentik

## Applications through authentik-operator

OIDC applications are declared as `AuthentikOAuth2Application` resources in the
app's own directory (`app/authentikapplication.yaml`). The
[authentik-operator](https://github.com/JeffResc/authentik-k8s-operator) in
`security/authentik-operator` creates the provider and application through the
authentik API. It also generates the client ID and secret and writes them to a
Secret next to the resource, so no secret is made by hand or stored in 1Password.

### Adding an app

- Copy `authentikapplication.yaml` from karakeep or paperless and list it in the
  app's `kustomization.yaml`.
- Set `spec.secret.template` to the keys the app reads. Template fields include
  `.ClientID`, `.ClientSecret` and `.ProviderInfoURL` (the discovery URL).
- Add `dependsOn: authentik-operator` (namespace `security`) to the app's `ks.yaml`
  so the CRD exists before the resource is applied.
- If the app needs a value inside a larger setting (paperless's
  `PAPERLESS_SOCIALACCOUNT_PROVIDERS` JSON), load it as an earlier `env` entry and
  reference it as `$(VAR)`.
- An application already created in the UI must be deleted first: the operator
  won't adopt a provider or application it didn't create.

### Behaviour to know

- The operator re-applies every resource every 5 minutes, so UI edits to fields
  it manages are overwritten. Edit the resource instead.
- Deleting the resource deletes the provider and application in authentik.
- The slug can't be changed. Rotating the client secret means recreating the
  resource, which also gives the app a new client ID.
- The provider is named `<slug>-provider`. Errors show in the resource status and
  the operator logs.

### Apps outside the cluster

zot and Forgejo run in Docker on holocron. Their resources live in
`security/authentik-operator/external`, each with a `PushSecret` that copies the
generated client to the app's 1Password item. The secret stays in 1Password after
the resource is deleted (`deletionPolicy: None`).

- zot: doco-cd reads `zot_oidc_client_id` and `zot_oidc_client_secret` from the
  `zot` item when it deploys. The merge webhook usually runs before the PushSecret
  has written the new client, so doco-cd sees no change and skips zot. The next
  hourly poll picks it up; trigger a poll in doco-cd to apply it sooner.
- Forgejo keeps its authentication source `Codewalker` in its own database. After the
  client changes, copy `authentik_client_id` and `authentik_client_secret` from the
  `forgejo` item into it:

  ```sh
  docker exec -u 1000 forgejo forgejo admin auth list
  docker exec -u 1000 forgejo forgejo admin auth update-oauth --id <ID> \
    --key '<authentik_client_id>' --secret '<authentik_client_secret>'
  ```

Immich only reads OAuth settings from its admin UI. Its `PushSecret` copies the
client to the `immich` item (`IMMICH_AUTHENTIK_CLIENT_ID`,
`IMMICH_AUTHENTIK_CLIENT_SECRET`); enter them under Administration → Settings →
OAuth.
