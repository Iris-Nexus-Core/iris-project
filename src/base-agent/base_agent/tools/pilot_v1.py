"""Pilot V1 tool stubs.

Target spec from the Monday, November 16, 2026 morning call: Pilot works in the
trades (renovations, flooring, walls, tile, some gas and electrical work),
mostly residential, and runs side businesses (buying, restoring and selling).
He needs an agent that organizes his work and speaks in jobs and materials, not
tech jargon. His YouTube plans may change direction, so the YouTube backbone
stays direction agnostic: scheduling, titling, pulling from a source folder and
pushing to upload are built once, and the content strategy can change without
touching the agent.

All four tools are interfaces only. TODO items mark what each needs. None makes
a network call, touches a calendar, or uploads anything.
"""
from . import Tool, ToolResult


class TradesLanguageHelper(Tool):
    name = "trades_language"
    description = "Rephrase and organize in the language of jobs, materials and site work (UK English)."

    def run(self, payload: dict) -> ToolResult:
        text = payload.get("text", "")
        # TODO: plain-trades glossary (UK terms), job and materials list builder,
        # quote and invoice wording. Offline, no external call.
        return ToolResult("stub", {"input_chars": len(text)}, "trades language helper not built")


class AppointmentSetter(Tool):
    name = "appointment_setting"
    description = "Propose and hold appointment slots for jobs and viewings."

    def run(self, payload: dict) -> ToolResult:
        # TODO: calendar connector chosen by Pilot and Drayden; propose slots,
        # confirm with Pilot before anything is booked or sent to a customer.
        return ToolResult("stub", {"requested": sorted(payload)}, "appointment setting not built; nothing booked")


class OpportunityCrawler(Tool):
    name = "opportunity_crawl"
    description = "Surface new work and buy/sell opportunities without Pilot having to remember to check."

    def run(self, payload: dict) -> ToolResult:
        # TODO: source list (job boards, marketplaces) approved by Pilot; read-only;
        # results go to the update queue as on_request items, never unprompted.
        return ToolResult("stub", {"sources": []}, "opportunity crawling not built; no sources contacted")


class YouTubeBackbone(Tool):
    name = "youtube_backbone"
    description = "Direction-agnostic channel pipeline: schedule, title, pull from source folder, push to upload."
    STAGES = ("schedule", "title", "pull_source", "push_upload")

    def run(self, payload: dict) -> ToolResult:
        stage = payload.get("stage", "")
        if stage not in self.STAGES:
            return ToolResult("error", {"stages": list(self.STAGES)}, f"unknown stage {stage!r}")
        # TODO per stage. push_upload must stay disabled until Pilot confirms
        # rights to the material (repackaged content needs a licence check).
        return ToolResult("stub", {"stage": stage}, f"{stage} not built; nothing uploaded")


PILOT_V1_TOOLS = [TradesLanguageHelper(), AppointmentSetter(), OpportunityCrawler(), YouTubeBackbone()]
