package ai.iris.capture.net

import org.json.JSONObject
import java.nio.ByteBuffer
import java.nio.ByteOrder

/** Wire protocol v1 of jobs/audio-cortex/browser_ingest.py, reused exactly; "source"/"stream" in auth are the
 * optional extension (ignored by the sibling server). Same as windows/iris_capture/wire.py. */
object Wire {
    const val PATH = "/ws"
    const val HDR_BYTES = 12                     // <uint32 LE seq><float64 LE client epoch ms>
    val FATAL_CLOSE = mapOf(4401 to "unauthorized", 4410 to "replaced")

    fun wsUrl(base: String): String {
        var b = base.trim().trimEnd('/').replace("https://", "wss://").replace("http://", "ws://")
        if (!b.endsWith(PATH)) b += PATH
        return b
    }

    fun auth(ticket: String, source: String, stream: String, version: String): String = JSONObject()
        .put("type", "auth").put("ticket", ticket).put("client", "$source/$version $stream")
        .put("source", source).put("stream", stream).toString()

    fun capture(sampleRateIn: Int, aec: Boolean, source: String, stream: String): String = JSONObject()
        .put("type", "capture").put("aec", aec).put("ns", false).put("agc", false)
        .put("sample_rate_in", sampleRateIn).put("source", source).put("stream", stream).toString()

    fun captureStop(): String = JSONObject().put("type", "capture_stop").toString()
    fun tping(nowMs: Double): String = JSONObject().put("type", "tping").put("c", nowMs).toString()

    fun packFrame(seq: Long, capTSeconds: Double, pcm: ShortArray): ByteArray {
        val bb = ByteBuffer.allocate(HDR_BYTES + pcm.size * 2).order(ByteOrder.LITTLE_ENDIAN)
        bb.putInt((seq and 0xFFFFFFFFL).toInt())
        bb.putDouble(capTSeconds * 1000.0)
        for (s in pcm) bb.putShort(s)
        return bb.array()
    }

    /** Min-RTT clock offset (server minus client), last 8 samples. Returns the "clock" message to send. */
    class Clock {
        private val samples = ArrayDeque<Pair<Double, Double>>()
        fun pong(c: Double, s: Double, nowMs: Double): String {
            val rtt = nowMs - c
            val off = s - (c + rtt / 2)
            samples.addLast(rtt to off); while (samples.size > 8) samples.removeFirst()
            val best = samples.minByOrNull { it.first }!!
            return JSONObject().put("type", "clock").put("offset_ms", best.second).put("rtt_ms", best.first).toString()
        }
    }
}
