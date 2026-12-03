# authentik

## Applications as blueprints

OIDC applications are declared as [authentik blueprints](https://docs.goauthentik.io/customize/blueprints/)
in `app/blueprints/`, so adding an app needs no clicks in the admin UI and no
hand-made client secret.

How a client secret flows, using paperless as the example:

1. `selfhosted/paperless/app/authentik-oidc.yaml` generates the secret
   `paperless-oidc` in the app's own namespace (`Password` generator,
   `refreshPolicy: CreatedOnce`). The app reads `client_secret` from it.
2. The same file grants the `security/authentik-secret-reader` ServiceAccount
   `get` on that one secret (`resourceNames`), nothing else.
3. The `kubernetes-selfhosted` SecretStore here authenticates as that
   ServiceAccount. It is a namespaced `SecretStore`, so only ExternalSecrets in
   `security` can use it.
4. The `authentik-blueprint-paperless` ExternalSecret reads the secret and renders
   `blueprints/paperless.yaml` (shipped as the `authentik-blueprint-templates`
   ConfigMap) into a Secret.
5. The worker mounts every `authentik-blueprint-*` Secret under
   `/blueprints/codewalker` through one projected volume. authentik applies a
   blueprint when its file content changes, and re-checks hourly.

### Adding an app

- In the app directory: copy `authentik-oidc.yaml` from paperless and rename it.
  Point the app's client ID at the slug and its client secret at the generated
  secret.
- Here: add `blueprints/<app>.yaml`, list it in the `configMapGenerator`, add an
  `authentik-blueprint-<app>` ExternalSecret, and add the Secret to the worker's
  projected volume.
- An app in a namespace without a store yet also needs a
  `kubernetes-<namespace>` SecretStore.
- If the app needs the secret inside a larger value (paperless's
  `PAPERLESS_SOCIALACCOUNT_PROVIDERS` JSON), load it as an earlier `env` entry
  and reference it as `$(VAR)` instead of templating it from 1Password.

### Behaviour to know

- Blueprint-managed fields are reset on every apply; edit them here, not in the UI.
  Fields the blueprint doesn't set keep their UI values.
- Deleting a blueprint file doesn't delete the provider/application. Set
  `state: absent` on its entries and let it apply first, then remove it.
- Status and errors show under **Customization → Blueprints** in the admin UI
  and in the task logs (**System → Tasks**). The worker logs only cover tasks
  that ran on that pod.
- A blueprint in `error` is retried at the next hourly discovery. To retry right
  away, use **Apply** in the blueprint list.
- The worker rolls out with `maxSurge: 0`, so the old pod stops before the new
  one starts. Otherwise the old pod could run the new pod's apply task without
  the new mount and fail with `No such file or directory`.
