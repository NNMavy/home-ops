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

## Geo-block import (per-country minimums)

`KP` (1 range) and `CU` (21) were rejected by the old flat 50-line floor. Minimums are now per country in the playbook. Run order: check, then real run.

```sh
ansible-playbook -i hyperdrive, ansible/hyperdrive/playbook.yaml --tags geo-block --check --diff
ansible-playbook -i hyperdrive, ansible/hyperdrive/playbook.yaml --tags geo-block
```

Then on the host (paste back both outputs):

```sh
sudo journalctl -u crowdsec-geo-import --since "10 min ago" --no-pager | grep -E "ranges|imported|ERROR|WARN"; grep geo_block /var/lib/node_exporter/textfile/geo_block.prom
```

Expect 7 `ranges (fresh)` lines (KP 1, CU 21), no WARN/ERROR, `stale_countries 0` and a `country_last_success_timestamp_seconds` line for each of the 7 countries. Then compare the decision count before and after the run:

```sh
docker exec crowdsec cscli decisions list --origin cscli-import --limit 0 -o json | python3 -c 'import json,sys; print(len(json.load(sys.stdin) or []))'
```

It rises by 22 (KP + CU) versus before the run, assuming the other 5 countries were already loaded. Rollback: revert the PR and re-run the playbook with `--tags geo-block`.
