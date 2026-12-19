package com.maweshi.server

import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Build
import android.os.Bundle
import android.view.Gravity
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import java.net.HttpURLConnection
import java.net.URL
import kotlin.concurrent.thread

/**
 * Starts / stops the Pak Maweshi Python server that lives in Termux (folder ~/pm-new).
 * It sends a RUN_COMMAND request to Termux; the server itself keeps running inside Termux.
 */
class MainActivity : Activity() {

    private val termuxPermission = "com.termux.permission.RUN_COMMAND"
    private val termuxHome = "/data/data/com.termux/files/home"
    private val termuxBash = "/data/data/com.termux/files/usr/bin/bash"
    private val projectFolder = "pm-new"
    private val port = 8791

    private lateinit var statusView: TextView
    @Volatile private var watching = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.statusBarColor = Color.parseColor("#14532D")

        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(20), dp(24), dp(20), dp(24))
            setBackgroundColor(Color.parseColor("#F3F5F1"))
        }

        root.addView(TextView(this).apply {
            text = "🐄 پاک مویشی سرور"
            textSize = 26f
            typeface = Typeface.DEFAULT_BOLD
            setTextColor(Color.parseColor("#14532D"))
            gravity = Gravity.CENTER
        })
        root.addView(TextView(this).apply {
            text = "Pak Maweshi server control"
            textSize = 14f
            setTextColor(Color.parseColor("#5B6B5F"))
            gravity = Gravity.CENTER
            setPadding(0, dp(2), 0, dp(18))
        })

        statusView = TextView(this).apply {
            text = "⏳ حالت چیک ہو رہی ہے…"
            textSize = 20f
            typeface = Typeface.DEFAULT_BOLD
            gravity = Gravity.CENTER
            setPadding(dp(12), dp(18), dp(12), dp(18))
            background = box("#FFFFFF", "#D5DDD2")
        }
        root.addView(statusView, lp(0, 0, 0, 16))

        root.addView(bigButton("▶  سرور چلائیں  (Start)", "#1B7A43") { startServer() }, lp(0, 0, 0, 12))
        root.addView(bigButton("■  سرور بند کریں  (Stop)", "#B3261E") { stopServer() }, lp(0, 0, 0, 12))
        root.addView(bigButton("Termux کھولیں", "#475569") { openTermux() }, lp(0, 0, 0, 20))

        root.addView(TextView(this).apply {
            text = "پہلی بار سیٹ اپ (Termux میں ایک بار):\n" +
                "mkdir -p ~/.termux\n" +
                "echo \"allow-external-apps=true\" >> ~/.termux/termux.properties\n" +
                "termux-reload-settings\n\n" +
                "پھر یہاں «Start» دبائیں اور اجازت دیں۔ سرور Termux کے اندر چلتا ہے، " +
                "اس لیے Termux انسٹال رہنا ضروری ہے۔"
            textSize = 13f
            setTextColor(Color.parseColor("#374151"))
            setPadding(dp(14), dp(12), dp(14), dp(12))
            background = box("#FFFFFF", "#D5DDD2")
        })

        setContentView(ScrollView(this).apply { addView(root) })
    }

    override fun onResume() {
        super.onResume()
        watching = true
        thread(isDaemon = true) {
            while (watching) {
                val up = pingServer()
                runOnUiThread {
                    statusView.text = if (up) "✅ سرور چل رہا ہے" else "⛔ سرور بند ہے"
                    statusView.setTextColor(Color.parseColor(if (up) "#1B7A43" else "#B3261E"))
                }
                try { Thread.sleep(3000) } catch (_: InterruptedException) { }
            }
        }
    }

    override fun onPause() {
        watching = false
        super.onPause()
    }

    private fun pingServer(): Boolean = try {
        val c = URL("http://127.0.0.1:$port/api/ping").openConnection() as HttpURLConnection
        c.connectTimeout = 1500
        c.readTimeout = 1500
        val body = c.inputStream.bufferedReader().use { it.readText() }
        c.disconnect()
        body.contains("\"ok\"")
    } catch (_: Exception) {
        false
    }

    private fun startServer() {
        // Runs in a real Termux session (not shown) so the server keeps running; keeps the phone awake for it.
        runInTermux("cd $termuxHome/$projectFolder && termux-wake-lock; exec ./start.sh", inSession = true)
        toast("سرور چلایا جا رہا ہے… چند سیکنڈ انتظار کریں")
    }

    private fun stopServer() {
        runInTermux("cd $termuxHome/$projectFolder && ./stop.sh; termux-wake-unlock", inSession = false)
        toast("سرور بند کیا جا رہا ہے…")
    }

    private fun openTermux() {
        val i = packageManager.getLaunchIntentForPackage("com.termux")
        if (i == null) toast("Termux انسٹال نہیں ملا") else startActivity(i)
    }

    private fun runInTermux(script: String, inSession: Boolean) {
        if (Build.VERSION.SDK_INT >= 23 &&
            checkSelfPermission(termuxPermission) != PackageManager.PERMISSION_GRANTED
        ) {
            requestPermissions(arrayOf(termuxPermission), 1)
            toast("اجازت دے دیں، پھر دوبارہ بٹن دبائیں")
            return
        }
        val i = Intent("com.termux.RUN_COMMAND").apply {
            setClassName("com.termux", "com.termux.app.RunCommandService")
            putExtra("com.termux.RUN_COMMAND_PATH", termuxBash)
            putExtra("com.termux.RUN_COMMAND_ARGUMENTS", arrayOf("-c", script))
            putExtra("com.termux.RUN_COMMAND_WORKDIR", termuxHome)
            putExtra("com.termux.RUN_COMMAND_BACKGROUND", !inSession)
            if (inSession) putExtra("com.termux.RUN_COMMAND_SESSION_ACTION", "2")
        }
        try {
            if (Build.VERSION.SDK_INT >= 26) startForegroundService(i) else startService(i)
        } catch (e: Exception) {
            statusView.text = "❌ Termux سے رابطہ نہیں ہوا"
            toast("Termux انسٹال ہے؟ allow-external-apps=true لگایا؟ (" + (e.message ?: "error") + ")")
        }
    }

    // ---- small UI helpers ----
    private fun dp(v: Int) = (v * resources.displayMetrics.density).toInt()

    private fun lp(l: Int, t: Int, r: Int, b: Int) =
        LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT)
            .apply { setMargins(dp(l), dp(t), dp(r), dp(b)) }

    private fun box(fill: String, stroke: String) = GradientDrawable().apply {
        setColor(Color.parseColor(fill))
        cornerRadius = dp(14).toFloat()
        setStroke(dp(1), Color.parseColor(stroke))
    }

    private fun bigButton(label: String, color: String, onClick: () -> Unit) = Button(this).apply {
        text = label
        textSize = 18f
        isAllCaps = false
        typeface = Typeface.DEFAULT_BOLD
        setTextColor(Color.WHITE)
        background = GradientDrawable().apply {
            setColor(Color.parseColor(color))
            cornerRadius = dp(14).toFloat()
        }
        minimumHeight = dp(58)
        setOnClickListener { onClick() }
    }

    private fun toast(msg: String) = Toast.makeText(this, msg, Toast.LENGTH_LONG).show()
}
