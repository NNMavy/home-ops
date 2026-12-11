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

## SSH 22222 home-IP only

The earlier paste showed two leftover any-source rules: `22222` with no proto (rule 1) and its `22222 (v6)` twin (rule 8). The old delete only matched `22222/tcp`, so both stayed and DE check-host nodes could connect. The playbook now also deletes the no-proto rule (ufw removes the v4 and v6 entries together) after the home rule exists, then fails the run if any other 22222 rule remains. Run from the home connection, not the backup ISP. Lockout fallback: provider console.

```sh
sudo ufw status numbered | grep 22222
ansible-playbook -i hyperdrive, ansible/hyperdrive/playbook.yaml --tags firewall --check --diff
```

Paste back the grep. Before the run it lists the home rule plus the no-proto v4 and v6 rules. Then the real run, and the same grep:

```sh
ansible-playbook -i hyperdrive, ansible/hyperdrive/playbook.yaml --tags firewall
sudo ufw status numbered | grep 22222
```

Expect only `22222/tcp ALLOW IN 86.90.235.18 # ssh-home-only`, no `(v6)` line, and the `Assert SSH is home-IP only` task OK. 80, 443, 51820/udp and the 172.18.0.0/16 rules are untouched. Then check-host.net TCP to `hyperdrive:22222` from 3+ non-blocked nodes should time out, and `ssh` from home still works. Rollback: revert the PR and re-run `--tags firewall` (re-add any-source with `sudo ufw allow 22222/tcp` via the console if locked out).

## Alert path tests (local ban, reboot-required, backup ISP)

Live read-only check in Prometheus: `cs_active_decisions` has `origin`, `reason` and `action`. Today only `CAPI` and `cscli-import` series exist, none with `origin=crowdsec`. `node_reboot_required{host="hyperdrive"}` exists and is 0. `CrowdSecLocalBan` is `severity: info`, so it takes the default `ntfy` receiver (low priority, silent).

One mismatch fixed: `cscli decisions add` records `origin=cscli`, which the old `origin="crowdsec"` selector never matched. The alert and the dashboard panel now match `crowdsec|cscli`. Offline only: no ntfy delivery has been seen yet.

Local ban (TEST-NET address, hits no real user). On the host:

```sh
docker exec crowdsec cscli decisions add --ip 192.0.2.1 --duration 10m --reason test
```

Within about 3 min (1m scrape plus 1m group wait) `ℹ️ CrowdSecLocalBan` (reason test) should arrive on ntfy topic `alertmanager`. 10m instead of 5m leaves the alert time to fire. Then clean up and expect the "✅ Resolved" message:

```sh
docker exec crowdsec cscli decisions delete --ip 192.0.2.1
```

Reboot-required metric. The timer refreshes every 15 min, so force a run, check, and remove the marker right away. The alert has `for: 24h`, so no ntfy is expected from this test; it proves the metric path only.

```sh
sudo touch /var/run/reboot-required && sudo systemctl start node-reboot-required.service && grep node_reboot /var/lib/node_exporter/textfile/reboot_required.prom
sudo rm /var/run/reboot-required && sudo systemctl start node-reboot-required.service
```

Expect `node_reboot_required 1`, then 0 after the removal. After the next scrape, `ALERTS{alertname="HyperdriveRebootRequired",alertstate="pending"}` should appear in Prometheus and go away again.

Backup-ISP failover (once, from home on the backup connection):

1. `ssh -p 22222 hyperdrive` must time out (SSH is home-IP only). The metrics scrape is home-IP only too, so `HyperdriveMetricsUnavailable` fires after 5m (critical, ntfy). That is expected, not a fault.
2. The tunnel must keep working: open a tunnelled app hostname from the backup ISP, and Gatus `hyperdrive | public app` stays green.
3. Switch back to the primary ISP: ssh works and the critical alert resolves.
