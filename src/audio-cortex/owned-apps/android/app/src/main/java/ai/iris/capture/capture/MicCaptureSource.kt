package ai.iris.capture.capture

import android.annotation.SuppressLint
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioRecord
import android.media.AudioRecordingConfiguration
import android.media.MediaRecorder
import android.os.Handler
import android.os.Looper

/**
 * Microphone via AudioRecord at 16 kHz mono PCM16 (Android resamples). Source VOICE_RECOGNITION (no echo
 * cancellation, not privacy-sensitive) by default; VOICE_COMMUNICATION when aec=true (echo cancellation on).
 * Detects when Android silences this capture (another app, e.g. a voice call, holds the mic) via
 * AudioRecordingCallback and reports it as status "silenced".
 */
class MicCaptureSource(private val audio: AudioManager, private val aec: Boolean = false) :
    BaseCaptureSource("owned_app.android") {
    @Volatile private var running = false
    @Volatile var silenced = false; private set
    @Volatile var frames = 0L; private set
    @Volatile var error: String? = null; private set
    private var thread: Thread? = null
    private var rec: AudioRecord? = null
    private val framer = Framer()
    private val cb = object : AudioManager.AudioRecordingCallback() {
        override fun onRecordingConfigChanged(configs: MutableList<AudioRecordingConfiguration>) {
            val sid = rec?.audioSessionId ?: return
            configs.firstOrNull { it.clientAudioSessionId == sid }?.let { silenced = it.isClientSilenced }
        }
    }

    @SuppressLint("MissingPermission")   // RECORD_AUDIO is checked by MainActivity before the service starts
    override fun start() {
        if (running) return
        running = true; error = null; framer.reset()
        val src = if (aec) MediaRecorder.AudioSource.VOICE_COMMUNICATION else MediaRecorder.AudioSource.VOICE_RECOGNITION
        val minBuf = AudioRecord.getMinBufferSize(16000, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
        val r = AudioRecord(src, 16000, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT,
            maxOf(minBuf, 16000 * 2 / 5))
        if (r.state != AudioRecord.STATE_INITIALIZED) { error = "AudioRecord not initialized"; running = false; r.release(); return }
        rec = r
        audio.registerAudioRecordingCallback(cb, Handler(Looper.getMainLooper()))
        thread = Thread({ loop(r) }, "iris-mic").also { it.start() }
    }

    private fun loop(r: AudioRecord) {
        val block = ShortArray(FrameFormat.SAMPLES_PER_FRAME)
        try {
            r.startRecording()
            while (running) {
                val n = r.read(block, 0, block.size)
                if (n <= 0) { if (n < 0) { error = "read error $n"; break } else continue }
                val t = System.currentTimeMillis() / 1000.0 - n / 16000.0
                framer.push(block, n, t) { capT, pcm -> frames++; emit(capT, pcm) }
            }
        } catch (e: Throwable) { error = e.toString() }
        finally { try { r.stop() } catch (_: Throwable) {}; r.release(); running = false }
    }

    override fun stop() {
        running = false
        try { audio.unregisterAudioRecordingCallback(cb) } catch (_: Throwable) {}
        thread?.join(1500); thread = null; rec = null; framer.reset()
    }

    val isRunning get() = running

    override fun status() = mapOf("source" to name, "running" to running, "capturing" to (running && !silenced),
        "silenced" to silenced, "frames" to frames, "error" to error, "aec" to aec,
        "frame_format" to mapOf("codec" to FrameFormat.CODEC, "sample_rate" to 16000, "channels" to 1, "frame_ms" to 20))
}
