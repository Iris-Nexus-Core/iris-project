package ai.iris.capture.net

import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okio.ByteString
import okio.ByteString.Companion.toByteString
import org.json.JSONObject
import java.util.concurrent.Executors
import java.util.concurrent.ScheduledFuture
import java.util.concurrent.TimeUnit

/**
 * One authenticated WebSocket to the box ingest for ONE stream ("mic" or "outbound").
 * Owns this stream's reconnect, and nothing else does: 2 s reset after a link that carried frames or stayed up 5 s,
 * doubling to 60 s; never reconnects after 4401 (unauthorized) or 4410 (replaced). Keepalive: WebSocket ping 20 s.
 */
class Uplink(
    private val baseUrl: String, private val ticket: String, private val source: String,
    val stream: String, private val version: String, private val onServer: (Uplink) -> Unit,
) {
    @Volatile var accepting = false; private set
    @Volatile var reason: String = "connecting"; private set
    @Volatile var fatal: String? = null; private set
    @Volatile var connected = false; private set
    @Volatile var sent = 0L; private set
    @Volatile var dropped = 0L; private set
    private var ws: WebSocket? = null
    private var stopped = true
    private var backoffMs = 2000L
    private var openedAt = 0L
    private var sentThisLink = 0L
    private var seq = 0L
    private var announced = false
    private val clock = Wire.Clock()
    private val exec = Executors.newSingleThreadScheduledExecutor()
    private var pingTask: ScheduledFuture<*>? = null
    private val client = OkHttpClient.Builder().pingInterval(20, TimeUnit.SECONDS)
        .readTimeout(0, TimeUnit.MILLISECONDS).build()

    fun start() { exec.execute { if (stopped) { stopped = false; fatal = null; connect() } } }

    fun stop() {
        exec.execute {
            stopped = true; pingTask?.cancel(false)
            ws?.close(1000, "stop"); ws = null; connected = false; accepting = false
        }
    }

    private fun connect() {
        if (stopped || fatal != null) return
        reason = "connecting"; announced = false; sentThisLink = 0
        ws = client.newWebSocket(Request.Builder().url(Wire.wsUrl(baseUrl)).build(), listener)
    }

    private val listener = object : WebSocketListener() {
        override fun onOpen(webSocket: WebSocket, response: Response) {
            exec.execute {
                connected = true; openedAt = System.currentTimeMillis()
                webSocket.send(Wire.auth(ticket, source, stream, version))
                var n = 0
                pingTask?.cancel(false)
                pingTask = exec.scheduleWithFixedDelay({
                    if (n++ < 8 || n % 8 == 0) webSocket.send(Wire.tping(System.currentTimeMillis().toDouble()))
                }, 0, 400, TimeUnit.MILLISECONDS)   // 8 quick samples, then one every ~3.2 s
            }
        }

        override fun onMessage(webSocket: WebSocket, text: String) {
            val m = try { JSONObject(text) } catch (_: Exception) { return }
            when (m.optString("type")) {
                "ready", "state" -> {
                    accepting = m.optBoolean("accepting", false); reason = m.optString("reason", "")
                    onServer(this@Uplink)
                }
                "tpong" -> webSocket.send(clock.pong(m.getDouble("c"), m.getDouble("s"), System.currentTimeMillis().toDouble()))
            }
        }

        override fun onMessage(webSocket: WebSocket, bytes: ByteString) { /* the box never sends audio */ }

        override fun onClosing(webSocket: WebSocket, code: Int, reason: String) { webSocket.close(code, null) }

        override fun onClosed(webSocket: WebSocket, code: Int, reason: String) = down(code, reason)

        override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) = down(-1, t.toString())
    }

    private fun down(code: Int, why: String) {
        exec.execute {
            pingTask?.cancel(false)
            connected = false; accepting = false; ws = null
            Wire.FATAL_CLOSE[code]?.let { fatal = it }
            reason = if (fatal != null) "closed: $fatal" else "down: ${why.take(80)}"
            onServer(this)
            if (stopped || fatal != null) return@execute
            val good = sentThisLink > 0 || System.currentTimeMillis() - openedAt > 5000
            backoffMs = if (good) 2000L else minOf(60_000L, backoffMs * 2)
            exec.schedule({ connect() }, backoffMs, TimeUnit.MILLISECONDS)
        }
    }

    fun announce(sampleRateIn: Int, aec: Boolean) {
        exec.execute { if (!announced) { ws?.send(Wire.capture(sampleRateIn, aec, source, stream)); announced = true; seq = 0 } }
    }

    fun announceStop() { exec.execute { if (announced) { ws?.send(Wire.captureStop()); announced = false } } }

    /** Called from the capture thread. Drops instead of queueing when the link is slow (latency never grows). */
    fun sendFrame(capT: Double, pcm: ShortArray) {
        val w = ws
        if (w == null || !accepting || !announced) return
        if (w.queueSize() > 256 * 1024) { dropped++; return }
        if (w.send(Wire.packFrame(seq++, capT, pcm).toByteString())) { sent++; sentThisLink++ }
    }

    fun shutdown() { stop(); exec.shutdown() }
}
