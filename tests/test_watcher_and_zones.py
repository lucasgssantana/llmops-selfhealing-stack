import json, re, sys, tempfile, unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "systemd"))
import proxy_health_watcher as watcher


class TestProxyHealthWatcher(unittest.TestCase):
    def test_schema_alignment_and_sliding_window(self):
        now = datetime(2026, 12, 17, 12, 0, 0, tzinfo=timezone.utc)
        old_ts = (now - timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
        recent_ts = (now - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
        records = [
            {"ts": old_ts, "alias_req": "agent-native", "status": "fail", "dur_ms": 300850},
            {"ts": old_ts, "alias_req": "agent-native", "status": "fail", "dur_ms": 300850},
            {"ts": old_ts, "alias_req": "agent-native", "status": "fail", "dur_ms": 300850},
            {"ts": recent_ts, "alias_req": "closed-research", "status": "fail", "dur_ms": 12000},
            {"ts": recent_ts, "alias_req": "agent-fast", "status": "ok", "dur_ms": 950},
        ]
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "proxy_telemetry.jsonl"
            p.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")
            res = watcher.parse_telemetry_tail(p, window_minutes=15.0, now_utc=now)
            self.assertEqual(res["skipped_stale"], 3)
            self.assertEqual(res["fail_count"], 1)
            self.assertEqual(res["failing_models"], {"closed-research": 1})


class TestZoneIsolation(unittest.TestCase):
    def test_closed_zone_never_falls_back_to_open_or_nim(self):
        cfg = (REPO_ROOT / "proxy/config.hardened.template.yaml").read_text(encoding="utf-8")
        for line in cfg.split("fallbacks:", 1)[1].splitlines():
            m = re.match(r"^\s*-\s*([A-Za-z0-9_-]+)\s*:\s*\[([^\]]+)\]", line)
            if m and m.group(1).startswith(("closed-", "agent-", "n8n-")):
                for t in [x.strip().strip('"\'') for x in m.group(2).split(",")]:
                    self.assertFalse(t.startswith(("open-", "free-", "nim-")), f"Leak: {m.group(1)}->{t}")


if __name__ == "__main__":
    unittest.main()
