import tempfile, unittest
from pathlib import Path
from helpers import make_agent
from base_agent.logs import EventLog, AppendOnlyLog
from base_agent.datapath import Turn


class TestLogs(unittest.TestCase):
    def test_chain_verifies_and_detects_edit(self):
        p = Path(tempfile.mkdtemp()) / "x.jsonl"
        log = AppendOnlyLog(p)
        for i in range(3):
            log.append({"i": i})
        self.assertTrue(log.verify_chain())
        lines = p.read_text().splitlines()
        lines[1] = lines[1].replace('"i": 1', '"i": 9')
        p.write_text("\n".join(lines) + "\n")
        self.assertFalse(log.verify_chain())

    def test_deletion_detected(self):
        p = Path(tempfile.mkdtemp()) / "x.jsonl"
        log = AppendOnlyLog(p)
        for i in range(3):
            log.append({"i": i})
        lines = p.read_text().splitlines()
        p.write_text("\n".join([lines[0], lines[2]]) + "\n")
        self.assertFalse(log.verify_chain())

    def test_event_kinds_and_severity(self):
        ev = EventLog(Path(tempfile.mkdtemp()) / "e.jsonl")
        ev.event("miss", "went quiet", "critical")
        with self.assertRaises(ValueError):
            ev.event("oops", "x")
        with self.assertRaises(ValueError):
            ev.event("win", "x", "huge")

    def test_agent_logs_are_chained_with_offsets(self):
        a, _ = make_agent()
        a.handle(Turn("t1", "user", "hi")); a.handle(Turn("t2", "user", "again"))
        self.assertTrue(a.turn_log.verify_chain())
        self.assertTrue(a.memory.verify_chain())
        self.assertTrue(a.turn_log.read()[0]["ts"].endswith("-07:00"))


if __name__ == "__main__":
    unittest.main()
