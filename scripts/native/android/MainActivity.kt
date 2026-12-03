package com.pacing.powerplanner

import android.annotation.SuppressLint
import android.app.Dialog
import android.graphics.Color
import android.net.Uri
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.view.Gravity
import android.view.ViewGroup
import android.view.Window
import android.webkit.CookieManager
import android.webkit.WebResourceRequest
import android.webkit.WebStorage
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import io.flutter.embedding.android.FlutterActivity
import org.json.JSONObject
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder

class MainActivity : FlutterActivity() {
    private val mainHandler = Handler(Looper.getMainLooper())
    private var activeDialog: Dialog? = null
    private val triggerFileName = "hh_webview_trigger.json"

    private val pollRunnable = object : Runnable {
        override fun run() {
            checkWebViewTrigger()
            mainHandler.postDelayed(this, 500L)
        }
    }

    override fun onResume() {
        super.onResume()
        mainHandler.removeCallbacks(pollRunnable)
        mainHandler.post(pollRunnable)
    }

    override fun onPause() {
        mainHandler.removeCallbacks(pollRunnable)
        super.onPause()
    }

    override fun onDestroy() {
        mainHandler.removeCallbacks(pollRunnable)
        activeDialog?.dismiss()
        activeDialog = null
        super.onDestroy()
    }

    private fun candidateDirectories(): List<File> {
        val dirs = mutableListOf<File>()
        System.getProperty("java.io.tmpdir")?.let { dirs.add(File(it)) }
        dirs.add(cacheDir)
        dirs.add(File(filesDir, "data"))
        dirs.add(filesDir)
        filesDir.parentFile?.let { dirs.add(File(it, "app_flutter")) }
        return dirs
    }

    private fun checkWebViewTrigger() {
        var rawJson: String? = null
        for (dir in candidateDirectories()) {
            val f = File(dir, triggerFileName)
            if (f.exists()) {
                if (rawJson == null) {
                    rawJson = runCatching { f.readText(Charsets.UTF_8) }.getOrNull()
                }
                runCatching { f.delete() }
            }
        }

        val payload = rawJson ?: return
        runCatching {
            val obj = JSONObject(payload)
            val targetUrl = obj.optString("target_url", "")
            val callbackUrl = obj.optString("callback_url", "")
            val clearSession = obj.optBoolean("clear_session", false)
            if (targetUrl.isNotEmpty() && callbackUrl.isNotEmpty()) {
                openAuthDialog(targetUrl, callbackUrl, clearSession)
            }
        }
    }

    @SuppressLint("SetJavaScriptEnabled")
    private fun openAuthDialog(targetUrl: String, callbackUrl: String, clearSession: Boolean) {
        activeDialog?.dismiss()

        val dialog = Dialog(this, android.R.style.Theme_Black_NoTitleBar_Fullscreen)
        dialog.requestWindowFeature(Window.FEATURE_NO_TITLE)

        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.parseColor("#141920"))
            layoutParams = ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT
            )
        }

        val header = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(32, 24, 24, 24)
            setBackgroundColor(Color.parseColor("#1D2430"))
        }

        val titleView = TextView(this).apply {
            text = "Hammerhead / SRAM Login"
            setTextColor(Color.WHITE)
            textSize = 16f
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        }

        val closeBtn = Button(this).apply {
            text = "Abbrechen"
            setOnClickListener { dialog.dismiss() }
        }

        header.addView(titleView)
        header.addView(closeBtn)

        val webView = WebView(this).apply {
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                0,
                1f
            )
            settings.javaScriptEnabled = true
            settings.domStorageEnabled = true
            settings.javaScriptCanOpenWindowsAutomatically = true
        }

        var completed = false

        webView.webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(view: WebView?, request: WebResourceRequest?): Boolean {
                val uri = request?.url ?: return false
                return interceptCallbackUri(uri, callbackUrl, titleView, webView, dialog) {
                    if (!completed) {
                        completed = true
                        true
                    } else {
                        false
                    }
                }
            }
        }

        root.addView(header)
        root.addView(webView)
        dialog.setContentView(root)
        activeDialog = dialog
        dialog.show()

        if (clearSession) {
            WebStorage.getInstance().deleteAllData()
            CookieManager.getInstance().removeAllCookies {
                CookieManager.getInstance().flush()
                webView.loadUrl(targetUrl)
            }
        } else {
            webView.loadUrl(targetUrl)
        }
    }

    private fun interceptCallbackUri(
        uri: Uri,
        callbackUrl: String,
        titleView: TextView,
        webView: WebView,
        dialog: Dialog,
        claimOnce: () -> Boolean
    ): Boolean {
        val host = (uri.host ?: "").lowercase()
        val path = uri.path ?: ""
        if (host == "dashboard.hammerhead.io" && path.startsWith("/accounts/callback")) {
            val code = uri.getQueryParameter("code")
            if (!code.isNullOrEmpty()) {
                if (claimOnce()) {
                    titleView.text = "Verbinde mit Hammerhead…"
                    Thread {
                        val sep = if (callbackUrl.contains("?")) "&" else "?"
                        val fullUrl = callbackUrl + sep + "code=" + URLEncoder.encode(code, "UTF-8")
                        var status = 0
                        var body = ""
                        runCatching {
                            val conn = (URL(fullUrl).openConnection() as HttpURLConnection).apply {
                                connectTimeout = 15000
                                readTimeout = 15000
                                requestMethod = "GET"
                            }
                            status = conn.responseCode
                            val stream = if (status in 200..299) conn.inputStream else conn.errorStream
                            body = stream?.bufferedReader(Charsets.UTF_8)?.readText() ?: ""
                            conn.disconnect()
                        }
                        mainHandler.post {
                            if (status == 200) {
                                titleView.text = "✅ Verbunden!"
                                if (body.isNotEmpty()) {
                                    webView.loadDataWithBaseURL(null, body, "text/html", "UTF-8", null)
                                }
                                mainHandler.postDelayed({ dialog.dismiss() }, 700L)
                            } else {
                                titleView.text = "⚠️ Verbindung fehlgeschlagen"
                            }
                        }
                    }.start()
                }
                return true
            }
        }
        return false
    }
}
