package ai.iris.capture

import ai.iris.capture.capture.FrameFormat
import ai.iris.capture.capture.Framer
import ai.iris.capture.net.Wire
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.nio.ByteBuffer
import java.nio.ByteOrder

class WireAndFramerTest {
    @Test fun frameHeaderMatchesProtocolV1() {
        val pcm = ShortArray(320) { (it * 7).toShort() }
        val b = Wire.packFrame(7, 1234.5, pcm)
        assertEquals(12 + 640, b.size)
        val bb = ByteBuffer.wrap(b).order(ByteOrder.LITTLE_ENDIAN)
        assertEquals(7, bb.int)
        assertEquals(1234500.0, bb.double, 1e-6)
        assertEquals(0.toShort(), bb.short); assertEquals(7.toShort(), bb.short)
    }

    @Test fun seqWrapsAsUint32() {
        val bb = ByteBuffer.wrap(Wire.packFrame(0x1_0000_0002L, 0.0, ShortArray(1))).order(ByteOrder.LITTLE_ENDIAN)
        assertEquals(2, bb.int)
    }

    @Test fun authAndCaptureMessages() {
        val a = JSONObject(Wire.auth("v1.x", "owned_app.android", "outbound", "0.1.0"))
        assertEquals("auth", a.getString("type")); assertEquals("owned_app.android", a.getString("source"))
        assertEquals("outbound", a.getString("stream"))
        val c = JSONObject(Wire.capture(16000, false, "owned_app.android", "mic"))
        assertEquals("capture", c.getString("type")); assertEquals(false, c.getBoolean("aec"))
        assertEquals("wss://x.trycloudflare.com/ws", Wire.wsUrl("https://x.trycloudflare.com/"))
    }

    @Test fun clockUsesMinRtt() {
        val c = Wire.Clock()
        c.pong(1000.0, 6000.0, 1100.0)                               // rtt 100, off 4950
        val m = JSONObject(c.pong(2000.0, 7005.0, 2010.0))            // rtt 10,  off 5000
        assertEquals(10.0, m.getDouble("rtt_ms"), 1e-9); assertEquals(5000.0, m.getDouble("offset_ms"), 1e-9)
    }

    @Test fun framerCutsExact20msFramesWithTimes() {
        val f = Framer(); val out = mutableListOf<Pair<Double, ShortArray>>()
        val block = ShortArray(441) { it.toShort() }                  // odd block size
        var t = 100.0
        repeat(50) { f.push(block, block.size, t) { ct, p -> out += ct to p }; t += 441 / 16000.0 }
        assertEquals(50 * 441 / 320, out.size)
        assertTrue(out.all { it.second.size == FrameFormat.SAMPLES_PER_FRAME })
        for (i in 1 until out.size) assertEquals(0.02, out[i].first - out[i - 1].first, 1e-9)
        assertEquals(100.0, out[0].first, 1e-9)
    }

    @Test fun framerReanchorsAfterStall() {
        val f = Framer(); val out = mutableListOf<Double>()
        f.push(ShortArray(320), 320, 100.0) { ct, _ -> out += ct }
        f.push(ShortArray(320), 320, 105.0) { ct, _ -> out += ct }
        assertEquals(105.0, out[1], 1e-6)
    }
}
