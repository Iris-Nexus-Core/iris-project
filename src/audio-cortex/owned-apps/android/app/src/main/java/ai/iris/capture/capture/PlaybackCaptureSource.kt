package ai.iris.capture.capture

import android.annotation.SuppressLint
import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioPlaybackCaptureConfiguration
import android.media.AudioRecord
import android.media.projection.MediaProjection

/**
 * Outbound tap: other apps' PLAYBACK via AudioPlaybackCapture (Android 10+). Needs a MediaProjection token, which
 * Android only grants through its own consent dialog ("Start recording or casting?"), once per projection session.
 * Android limits WHAT can be captured: only usages MEDIA, GAME and UNKNOWN, and only from apps that allow it
 * (targetSdk >= 29 apps allow by default; any app can opt out with allowAudioPlaybackCapture=false or
 * setAllowedCapturePolicy). Audio played with USAGE_VOICE_COMMUNICATION (typical for voice-call apps) is NEVER
 * capturable this way. So this tap may hear nothing of Iris on a phone. Separate stream, never mixed into the mic.
 */
class PlaybackCaptureSource(private val projection: MediaProjection) : BaseCaptureSource("owned_app.android.outbound") {
    @Volatile private var running = false
    @Volatile var frames = 0L; private set
    @Volatile var error: String? = null; private set
    private var thread: Thread? = null
    private val framer = Framer()

    @SuppressLint("MissingPermission")
    override fun start() {
        if (running) return
        running = true; error = null; framer.reset()
        val cfg = AudioPlaybackCaptureConfiguration.Builder(projection)
            .addMatchingUsage(AudioAttributes.USAGE_MEDIA)
            .addMatchingUsage(AudioAttributes.USAGE_GAME)
            .addMatchingUsage(AudioAttributes.USAGE_UNKNOWN)
            .build()
        val fmt = AudioFormat.Builder().setEncoding(AudioFormat.ENCODING_PCM_16BIT).setSampleRate(16000)
            .setChannelMask(AudioFormat.CHANNEL_IN_MONO).build()
        val r = try {
            AudioRecord.Builder().setAudioFormat(fmt).setAudioPlaybackCaptureConfig(cfg)
                .setBufferSizeInBytes(16000 * 2 / 5).build()
        } catch (e: Throwable) { error = e.toString(); running = false; return }
        thread = Thread({
            val block = ShortArray(FrameFormat.SAMPLES_PER_FRAME)
            try {
                r.startRecording()
                while (running) {
                    val n = r.read(block, 0, block.size)
                    if (n < 0) { error = "read error $n"; break }
                    if (n == 0) continue
                    val t = System.currentTimeMillis() / 1000.0 - n / 16000.0
                    framer.push(block, n, t) { capT, pcm -> frames++; emit(capT, pcm) }
                }
            } catch (e: Throwable) { error = e.toString() }
            finally { try { r.stop() } catch (_: Throwable) {}; r.release(); running = false }
        }, "iris-outbound").also { it.start() }
    }

    override fun stop() { running = false; thread?.join(1500); thread = null; framer.reset() }
    val isRunning get() = running

    override fun status() = mapOf("source" to name, "running" to running, "capturing" to running, "frames" to frames,
        "error" to error, "mixed_into_mic" to false)
}
