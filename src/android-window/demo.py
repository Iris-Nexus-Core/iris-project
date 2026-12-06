"""End-to-end example against the MOCK phone only. Writes to examples/."""
import json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from android_window.approval import ApprovalBook
from android_window.audit import AuditLog
from android_window.channel import ChannelManager, BackoffPolicy
from android_window.hooks import default_registry
from android_window.protocol import Provenance
from android_window.transport import MockTransport, Endpoint
from android_window.window import Window

out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "examples",
                   "run-" + time.strftime("%Y%m%d-%H%M%S"))
os.makedirs(out, exist_ok=True)
phone = MockTransport(reachable={"usb": "device", "wifi": "absent"})
ch = ChannelManager(phone, [Endpoint("usb", "MOCK-SERIAL"), Endpoint("wifi", "mdns")],
                    policy=BackoffPolicy(max_rounds=3), sleep=lambda s: None, seed=1)
approvals = ApprovalBook()
w = Window(ch, default_registry(), AuditLog(os.path.join(out, "audit.jsonl")), approvals,
           place="android-phone")
me = Provenance("inst-demo-01", "test", "box", "test-harness")
for hook, args in [("battery", {}), ("memory", {}), ("storage", {}), ("foreground_app", {}),
                   ("notifications_count", {}), ("list_packages", {"scope": "third_party"})]:
    r = w.call(w.new_request(hook, args, me))
    print(hook, "->", json.dumps(r.result if r.ok else r.error))
print("-- link drops (cable pulled), next read reopens:")
phone.drop()
r = w.call(w.new_request("battery", {}, me)); print("battery ->", r.ok, ch.status.drops, "drop(s)")
print("-- mutating hook asked for by a test instance (refused before approval is even checked):")
r = w.call(w.new_request("set_animation_scale", {"scale": "0.5"}, me)); print(r.error)
print("audit chain verified:", w.audit.verify())
print("session record:", w.export_session())
print("output in", out)
