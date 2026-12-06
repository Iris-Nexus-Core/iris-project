package ai.iris.capture.capture

/**
 * The named capture module, same contract as jobs/audio-cortex/capture_source.py (CaptureSource) and
 * web/capture_source.js: start / stop / status / onFrames, ONE frame format:
 * 16 kHz, mono, little-endian int16 PCM, 20 ms per frame (320 samples). cap_t = epoch seconds of the first sample.
 * Raw audio lives only in memory.
 */
object FrameFormat {
    const val CODEC = "pcm_s16le"
    const val SAMPLE_RATE = 16000
    const val CHANNELS = 1
    const val FRAME_MS = 20
    const val SAMPLES_PER_FRAME = SAMPLE_RATE * FRAME_MS / 1000   // 320
}

typealias FrameCallback = (capT: Double, pcm: ShortArray) -> Unit

interface CaptureSource {
    val name: String
    fun start()
    fun stop()
    fun status(): Map<String, Any?>
    /** Subscribe; returns an unsubscribe function. */
    fun onFrames(cb: FrameCallback): () -> Unit
}

abstract class BaseCaptureSource(override val name: String) : CaptureSource {
    private val subs = java.util.concurrent.CopyOnWriteArrayList<FrameCallback>()
    override fun onFrames(cb: FrameCallback): () -> Unit { subs.add(cb); return { subs.remove(cb) } }
    protected fun emit(capT: Double, pcm: ShortArray) {
        for (cb in subs) try { cb(capT, pcm) } catch (_: Throwable) { }   // a bad subscriber never stops capture
    }
}
