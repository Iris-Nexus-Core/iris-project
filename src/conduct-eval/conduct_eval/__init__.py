"""Turn-Taking Conduct Evaluation for voice agents (self-reflection category).

A scored test protocol: scripted turn timelines are played into an agent through an adapter,
everything the agent says is recorded against the timeline, and the recording is scored.
See PROTOCOL.md. Standard library only; no network.
"""
__version__ = "1.0.0"
PROTOCOL_ID = "TTCE-1"
