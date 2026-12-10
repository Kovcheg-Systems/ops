"""Одноразовый запуск проверок и доставки событий."""
import argparse, json, logging, os, time
from pathlib import Path
from .checks import build_checks
from .channels import configured_channels
from .state import StateStore, enqueue, transition
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
QUEUE_MAX_AGE = 3 * 86400
INTERVAL_DRIFT_ALLOWANCE = 5

def interval_for(name):
    if name.startswith("tls:"): return 6 * 3600
    if name in ("disk", "memory"): return 300
    return 60

def run(config_path, state_path, now=None, checks=None, channels=None):
    now = time.time() if now is None else now
    config = json.loads(Path(config_path).read_text(encoding="utf-8"))
    store = StateStore(state_path)
    with store.locked():
        state = store.load()
        channel_map = {c.name: c for c in (channels if channels is not None else configured_channels(os.environ))}
        enabled = set(channel_map)
        if store.recovered_corrupt:
            enqueue(state, {"kind":"corrupt_state","text":"Состояние Сторожа повреждено, восстановлено с нуля"}, enabled, now)
        results = {}
        last_checked = state.setdefault("last_checked", {})
        for name, check in (checks if checks is not None else build_checks(config)).items():
            previous = last_checked.get(name)
            if previous is not None and now - previous < interval_for(name) - INTERVAL_DRIFT_ALLOWANCE:
                prior = state.get("checks", {}).get(name, {})
                results[name] = (prior.get("status", "OK") == "OK", "cached")
                continue
            try: ok, detail = check()
            except Exception as exc: ok, detail = False, type(exc).__name__
            results[name] = (ok, detail)
            last_checked[name] = now
            for event in transition(state, name, ok, now): enqueue(state, event, enabled, now)
        day = time.strftime("%Y-%m-%d", time.gmtime(now))
        if state.get("last_daily") != day:
            enqueue(state, {"kind":"daily","text":"Сторож жив","results":{k:v[0] for k,v in results.items()}}, enabled, now)
            state["last_daily"] = day
        pending, expired = [], 0
        for item in state["queue"]:
            created = item.get("created_at", item.get("enqueued_at", 0))
            if now - created > QUEUE_MAX_AGE:
                expired += 1
                continue
            if now < item.get("next_attempt", 0):
                pending.append(item); continue
            channel = channel_map.get(item["channel"])
            if channel is None: continue
            try:
                event = item["event"]
                if event.get("text"): message = event["text"]
                else:
                    prefix = {"bad":"Тревога","recovered":"Восстановлено","reminder":"Напоминание"}.get(event["kind"],"Событие")
                    message = prefix + ": " + event.get("check","")
                    if event["kind"] == "recovered" and event.get("since") is not None:
                        message += " (сбой длился " + str(max(0,int(now-event["since"]))) + " сек.)"
                channel.send(message)
            except Exception as exc:
                attempts = item.get("attempts",0)+1
                item["attempts"] = attempts
                item["next_attempt"] = now + min(21600,60*(2**min(attempts,8)))
                pending.append(item)
                logging.warning("delivery failed channel=%s error=%s",item["channel"],type(exc).__name__)
        if expired: logging.warning("discarded %d expired queue item(s)", expired)
        state["queue"] = pending
        store.save(state)
    return results

if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--config",default="/etc/storozh/config.json")
    parser.add_argument("--state",default="/var/lib/storozh/state.json")
    args=parser.parse_args()
    run(args.config,args.state)
