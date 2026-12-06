package ai.iris.capture

import android.content.Context

/** App-private settings (MODE_PRIVATE; allowBackup=false so they never leave the phone). The ticket is a revocable,
 * expiring ingest ticket, not a password: `owned_app_ingest.py rotate` on the box revokes it. */
class Prefs(ctx: Context) {
    private val p = ctx.getSharedPreferences("iris_capture", Context.MODE_PRIVATE)
    var url: String get() = p.getString("url", "") ?: ""; set(v) = p.edit().putString("url", v.trim()).apply()
    var ticket: String get() = p.getString("ticket", "") ?: ""; set(v) = p.edit().putString("ticket", v.trim()).apply()
    var outbound: Boolean get() = p.getBoolean("outbound", false); set(v) = p.edit().putBoolean("outbound", v).apply()
    var aec: Boolean get() = p.getBoolean("aec", false); set(v) = p.edit().putBoolean("aec", v).apply()
    var guestHere: Boolean get() = p.getBoolean("guest_here", false); set(v) = p.edit().putBoolean("guest_here", v).apply()
}
