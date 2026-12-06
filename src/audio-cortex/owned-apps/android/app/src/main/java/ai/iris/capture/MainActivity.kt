package ai.iris.capture

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.media.projection.MediaProjectionManager
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.text.InputType
import android.widget.Button
import android.widget.CheckBox
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView

/** Setup screen. Starting the service from HERE (app visible) is what Android requires for background mic access. */
class MainActivity : Activity() {
    private lateinit var prefs: Prefs
    private lateinit var statusView: TextView
    private val ui = Handler(Looper.getMainLooper())
    private val REQ_PERMS = 1
    private val REQ_PROJ = 2

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        prefs = Prefs(this)
        val col = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(40, 60, 40, 40) }
        val url = EditText(this).apply { hint = "Box ingest URL (https://...trycloudflare.com)"; setText(prefs.url) }
        val ticket = EditText(this).apply {
            hint = "Ingest ticket"; setText(prefs.ticket)
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
        }
        val outbound = CheckBox(this).apply { text = "Outbound tap (playback capture; asks Android for consent each start)"; isChecked = prefs.outbound }
        val aec = CheckBox(this).apply { text = "Echo cancellation on mic (off = Iris can hear the speaker through the mic)"; isChecked = prefs.aec }
        val guest = CheckBox(this).apply { text = "Guest's here (pause: mic closed, nothing sent)"; isChecked = prefs.guestHere
            setOnCheckedChangeListener { _, v -> prefs.guestHere = v } }
        val start = Button(this).apply { text = "Start (stays idle until the box selects this phone)" }
        val stop = Button(this).apply { text = "Stop" }
        statusView = TextView(this).apply { setPadding(0, 30, 0, 0) }
        listOf(url, ticket, outbound, aec, guest, start, stop, statusView).forEach { col.addView(it) }
        setContentView(ScrollView(this).apply { addView(col) })

        start.setOnClickListener {
            prefs.url = url.text.toString(); prefs.ticket = ticket.text.toString()
            prefs.outbound = outbound.isChecked; prefs.aec = aec.isChecked
            val need = mutableListOf(Manifest.permission.RECORD_AUDIO)
            if (android.os.Build.VERSION.SDK_INT >= 33) need += Manifest.permission.POST_NOTIFICATIONS
            val missing = need.filter { checkSelfPermission(it) != PackageManager.PERMISSION_GRANTED }
            if (missing.isNotEmpty()) requestPermissions(missing.toTypedArray(), REQ_PERMS) else begin()
        }
        stop.setOnClickListener { startService(Intent(this, CaptureService::class.java).setAction(CaptureService.ACTION_STOP)) }
        ui.post(object : Runnable { override fun run() { statusView.text = render(); ui.postDelayed(this, 1000) } })
    }

    private fun begin() {
        if (prefs.outbound) {
            val mpm = getSystemService(MediaProjectionManager::class.java)
            @Suppress("DEPRECATION") startActivityForResult(mpm.createScreenCaptureIntent(), REQ_PROJ)
        } else launch(0, null)
    }

    private fun launch(code: Int, data: Intent?) {
        val i = Intent(this, CaptureService::class.java).setAction(CaptureService.ACTION_START)
        if (data != null) i.putExtra(CaptureService.EXTRA_PROJ_CODE, code).putExtra(CaptureService.EXTRA_PROJ_DATA, data)
        startForegroundService(i)
    }

    @Deprecated("platform API")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode == REQ_PROJ) launch(resultCode, if (resultCode == RESULT_OK) data else null)   // declined: mic only
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) begin()
        else statusView.text = "Microphone permission was not granted."
    }

    private fun render(): String = CaptureService.status.entries.joinToString("\n") { "${it.key}: ${it.value}" }
}
