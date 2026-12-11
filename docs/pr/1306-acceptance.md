# #1306 acceptance: manual steps

Steps are appended per change, in rollout order.

## CrowdSec log acquisition

Compose now mounts the three acquisition files directly in `/etc/crowdsec/acquis.d/` (`hyperdrive-*.yaml`). CrowdSec reads that directory non-recursively, so the old `acquis.d/custom/` mount was never loaded.

After merge and the doco-cd deploy (the container is recreated):

```sh
docker exec crowdsec cscli metrics show acquisition
```

Expect `caddy` (`/var/log/caddy/access.log`) and two `journalctl` sources (kernel, ssh.service), each with lines read > 0 after a few minutes. Paste the output back.

Offline check (pinned v1.8.3 image, `crowdsec -t`): all three files load and configure; the old `custom/` layout loads none.
