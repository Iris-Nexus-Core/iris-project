package ai.iris.capture

import android.app.Activity
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.media.AudioManager
import android.media.projection.MediaProjection
import android.media.projection.MediaProjectionManager
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import ai.iris.capture.capture.MicCaptureSource
import ai.iris.capture.capture.PlaybackCaptureSource
import ai.iris.capture.net.Uplink

/**
 * OwnedAppCaptureSource.android. Foreground service, type microphone (+ mediaProjection when the outbound tap is on).
 *
 * Android rule this is built around: a microphone foreground service may only be STARTED while the app is visible
 * (or from a few exemptions); it then keeps mic access while it runs, even in the background. So the user starts it
 * once from the app screen; it then sits idle (link open, mic CLOSED) and opens the mic only while the box ingest
 * says accepting=true for owned_app.android (the box's single source selector) and the local Guest switch is off.
 * That is the "call open" trigger: the box flips accepting, not the phone. After a reboot it must be started again
 * from the screen (Android does not allow a mic service to start from boot on Android 14+/15).
 *
 * Owns: reconnect of its own links (in Uplink) and reopening its own AudioRecord. Nothing else restarts it.
 * Raw audio stays in memory. Nothing is written to disk except the settings the user typed.
 */
class CaptureService : Service() {
    companion object {
        const val ACTION_START = "ai.iris.capture.START"
        const val ACTION_STOP = "ai.iris.capture.STOP"
        const val EXTRA_PROJ_CODE = "proj_code"
        const val EXTRA_PROJ_DATA = "proj_data"
        const val SOURCE = "owned_app.android"
        const val NOTE_ID = 7
        @Volatile var status: Map<String, Any?> = mapOf("state" to "not running")
    }

    private val main = Handler(Looper.getMainLooper())
    private var mic: MicCaptureSource? = null
    private var outbound: PlaybackCaptureSource? = null
    private var projection: MediaProjection? = null
    private var micLink: Uplink? = null
    private var outLink: Uplink? = null
    private var aec = false
    private val tick = object : Runnable { override fun run() { apply(); main.postDelayed(this, 1000) } }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) { shutdown(); stopSelf(); return START_NOT_STICKY }
        val prefs = Prefs(this)
        if (prefs.url.isBlank() || prefs.ticket.isBlank()) { stopSelf(); return START_NOT_STICKY }
        aec = prefs.aec
        val code = intent?.getIntExtra(EXTRA_PROJ_CODE, 0) ?: 0
        @Suppress("DEPRECATION") val data: Intent? = intent?.getParcelableExtra(EXTRA_PROJ_DATA)
        val wantProj = prefs.outbound && code == Activity.RESULT_OK && data != null
        var type = ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE
        if (wantProj) type = type or ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION
        startForeground(NOTE_ID, note("Idle: waiting for the box"), type)
        if (wantProj && projection == null) {
            projection = (getSystemService(Context.MEDIA_PROJECTION_SERVICE) as MediaProjectionManager)
                .getMediaProjection(code, data!!)
        }
        if (micLink == null) {
            micLink = Uplink(prefs.url, prefs.ticket, SOURCE, "mic", BuildConfigVersion.NAME) { main.post { apply() } }
                .also { it.start() }
        }
        if (projection != null && outLink == null) {
            outLink = Uplink(prefs.url, prefs.ticket, SOURCE, "outbound", BuildConfigVersion.NAME) { main.post { apply() } }
                .also { it.start() }
        }
        main.removeCallbacks(tick); main.post(tick)
        return START_NOT_STICKY   // never auto-restarted by Android: a restart from the background could not open the mic
    }

    /** The only place devices are opened or closed. */
    private fun apply() {
        val guest = Prefs(this).guestHere
        val ml = micLink
        if (ml != null && ml.accepting && !guest) {
            val m = mic ?: MicCaptureSource(getSystemService(Context.AUDIO_SERVICE) as AudioManager, aec).also { src ->
                src.onFrames { t, pcm -> micLink?.sendFrame(t, pcm) }; mic = src
            }
            if (!m.isRunning) m.start()
            ml.announce(16000, aec)
        } else {
            mic?.stop(); mic = null; ml?.announceStop()
        }
        val ol = outLink; val pr = projection
        if (ol != null && pr != null && ol.accepting && !guest) {
            val o = outbound ?: PlaybackCaptureSource(pr).also { src ->
                src.onFrames { t, pcm -> outLink?.sendFrame(t, pcm) }; outbound = src
            }
            if (!o.isRunning) o.start()
            ol.announce(16000, false)
        } else {
            outbound?.stop(); outbound = null; ol?.announceStop()
        }
        val state = when {
            guest -> "paused (Guest's here)"
            mic?.silenced == true -> "SILENCED by Android (another app or a call holds the mic)"
            mic?.isRunning == true -> "capturing"
            ml?.fatal != null -> "stopped: ${ml.fatal}"
            else -> "idle: ${ml?.reason ?: "no link"}"
        }
        status = mapOf("state" to state, "mic" to mic?.status(), "outbound" to outbound?.status(),
            "mic_link" to ml?.let { mapOf("connected" to it.connected, "accepting" to it.accepting, "reason" to it.reason, "sent" to it.sent, "dropped" to it.dropped) },
            "outbound_link" to ol?.let { mapOf("connected" to it.connected, "accepting" to it.accepting, "reason" to it.reason, "sent" to it.sent) })
        if (state != lastState) {          // update the notification only when the state text changes
            lastState = state
            (getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager).notify(NOTE_ID, note(state))
        }
    }
    private var lastState: String? = null

    private fun note(text: String): Notification {
        val nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        nm.createNotificationChannel(NotificationChannel("capture", "Iris capture", NotificationManager.IMPORTANCE_LOW))
        val open = PendingIntent.getActivity(this, 0, Intent(this, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE)
        val stop = PendingIntent.getService(this, 1, Intent(this, CaptureService::class.java).setAction(ACTION_STOP), PendingIntent.FLAG_IMMUTABLE)
        return Notification.Builder(this, "capture").setSmallIcon(R.drawable.ic_mic).setContentTitle("Iris Capture")
            .setContentText(text).setOngoing(true).setContentIntent(open)
            .addAction(Notification.Action.Builder(null, "Stop", stop).build()).build()
    }

    private fun shutdown() {
        main.removeCallbacks(tick)
        mic?.stop(); mic = null; outbound?.stop(); outbound = null
        micLink?.shutdown(); micLink = null; outLink?.shutdown(); outLink = null
        projection?.stop(); projection = null
        status = mapOf("state" to "not running")
        if (Build.VERSION.SDK_INT >= 24) stopForeground(STOP_FOREGROUND_REMOVE)
    }

    override fun onDestroy() { shutdown(); super.onDestroy() }
}

object BuildConfigVersion { const val NAME = "0.1.0" }
