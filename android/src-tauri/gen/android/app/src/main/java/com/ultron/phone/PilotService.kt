package com.ultron.phone

import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.GestureDescription
import android.annotation.SuppressLint
import android.app.KeyguardManager
import android.content.Intent
import android.graphics.Color
import android.graphics.Path
import android.graphics.PixelFormat
import android.graphics.Rect
import android.graphics.drawable.GradientDrawable
import android.net.Uri
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import android.os.SystemClock
import android.view.Gravity
import android.view.KeyEvent
import android.view.WindowManager
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo
import android.view.accessibility.AccessibilityWindowInfo
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.SynchronousQueue
import java.util.concurrent.TimeUnit
import org.json.JSONArray
import org.json.JSONObject

/** An AI to ask: the address, key and settings the app already uses for chat. */
class PilotRoute(val url: String, val key: String, val body: JSONObject)

/**
 * Pilot on the phone: reads the screen as a numbered list, asks the AI for the next steps, does them.
 * Android starts this only after you switch Ultron on under Settings > Accessibility, and it does
 * nothing until the app hands it a request. Risky taps wait for your Yes on Ultron's own bar.
 * Stop: the STOP button, or Volume Down twice.
 *
 * Reading the windows and falling back from a click to a tap follow OpenPhoneUse
 * (MIT, Copyright (c) 2026 joungminsung, github.com/joungminsung/OpenPhoneUse): see android/CREDITS.md.
 */
class PilotService : AccessibilityService() {
    private class Item(val node: AccessibilityNodeInfo, val label: String, val pkg: String)
    private class Screen(val pkg: String, val text: String, val items: List<Item>)
    private class Stopped(why: String) : Exception(why)

    private val main = Handler(Looper.getMainLooper())
    @Volatile private var lastEvent = 0L
    @Volatile private var stopped = ""
    @Volatile private var http: HttpURLConnection? = null
    @Volatile private var running = false
    private var volumeAt = 0L
    private var bar: LinearLayout? = null
    private val answers = SynchronousQueue<Boolean>()

    override fun onServiceConnected() { on = this }
    override fun onUnbind(intent: Intent?): Boolean { on = null; halt("Pilot was switched off."); return super.onUnbind(intent) }
    override fun onInterrupt() = halt("Android stopped me.")
    override fun onAccessibilityEvent(event: AccessibilityEvent?) { lastEvent = SystemClock.uptimeMillis() }

    override fun onKeyEvent(event: KeyEvent): Boolean {
        if (BuildConfig.DEBUG) android.util.Log.d("UltronPilot", "KEY ${event.keyCode} ${event.action} running=$running")
        if (running && event.action == KeyEvent.ACTION_DOWN && event.keyCode == KeyEvent.KEYCODE_VOLUME_DOWN && event.repeatCount == 0) {
            if (event.eventTime - volumeAt < 700) halt("You pressed Volume Down twice, so I stopped.")
            volumeAt = event.eventTime
        }
        return false // the volume still changes
    }

    fun halt(why: String) {
        if (!running) return
        stopped = why
        answers.offer(false)
        http?.let { c -> Thread { c.disconnect() }.start() }
    }

    /** Does the request, off the main thread. Returns what to tell the user. */
    fun fly(request: String, routes: List<PilotRoute>): String {
        synchronized(this) {
            if (running) return "I'm already driving. Press STOP first."
            running = true
            stopped = ""
        }
        val said = try { drive(request, routes) } catch (e: Stopped) { e.message!! } catch (_: Exception) { "Pilot hit a problem, so I stopped." }
        running = false
        show(said, null)
        main.postDelayed({ if (!running) hide() }, 8000)
        return said
    }

    private fun drive(request: String, routes: List<PilotRoute>): String {
        val did = ArrayList<String>()
        var last = ""
        var same = 0
        var doubted = false
        repeat(ROUNDS) {
            show("Looking", listOf("STOP"))
            var screen = read()
            // Android hides some private screens (passwords, payments) from apps like this one.
            if (screen.items.isEmpty() && screen.pkg != packageName) // read() already looked three times
                // Nothing at all from the start: an app update can leave Android's switch on but dead.
                return if (did.isEmpty() && screen.pkg.isEmpty()) "Android isn't showing me your screen. In its Accessibility settings, switch Ultron Pilot off and on again."
                else "I can't see this screen, Android keeps it private. Please do this part yourself."
            val reply = ask(routes, "Request: $request\n\nDone so far:\n${did.takeLast(12).joinToString("\n").ifEmpty { "(nothing yet)" }}\n\nScreen now:\n${screen.text}")
            if (BuildConfig.DEBUG) android.util.Log.d("UltronPilot", "SCREEN\n${screen.text}\nREPLY\n$reply") // never in a release: screens hold personal text
            var acted = false
            for (line in PilotRules.commands(reply)) {
                val step = PilotRules.parse(line) ?: continue
                check()
                // Claimed right after acting: look at the result first.
                if (step.cmd == "done") {
                    if (acted) break
                    val missing = PilotRules.unproved(step.text, screen.text) ?: return step.text
                    if (doubted) return "${step.text.trimEnd('.')}. But I can't see $missing on the screen, so please check."
                    doubted = true
                    did.add("done -> NOT accepted: the screen doesn't show $missing. Read what it shows, and do it again if it's wrong")
                    acted = true
                    break
                }
                // The same step on the same screen, three times: it isn't working.
                same = if (line.trim() + screen.text == last) same + 1 else 1
                last = line.trim() + screen.text
                if (same >= 3) return "I tried ${line.trim().take(40)} three times and nothing changed, so I stopped."
                show(line.trim().take(60), listOf("STOP"))
                val result = act(step, screen)
                did.add("${line.trim().take(120)} -> $result")
                acted = true
                settle()
                if (step.cmd == "type" || step.cmd == "wait") continue
                // A keypad keeps its buttons, so the AI's next tap still means the same one. Else: new screen, new numbers.
                val now = if (step.cmd == "click") read() else break
                if (now.pkg != screen.pkg || !PilotRules.sameControls(screen.items.map { it.label }, now.items.map { it.label })) break
                screen = now
            }
            if (!acted) return "I couldn't work out what to do next, so I stopped."
        }
        return "I stopped after $ROUNDS screens. Tell me if there's more to do."
    }

    private fun check() {
        if (stopped.isNotEmpty()) throw Stopped(stopped)
        if (!getSystemService(PowerManager::class.java).isInteractive || getSystemService(KeyguardManager::class.java).isKeyguardLocked)
            throw Stopped("The phone locked, so I stopped.")
    }

    // -------------------------------------------------------------- reading
    /** Mid-animation a screen can read as empty, and the AI then guesses: look again first. */
    private fun read(): Screen {
        repeat(3) { readOnce().let { if (it.items.isNotEmpty()) return it }; SystemClock.sleep(700) }
        return readOnce()
    }

    private fun readOnce(): Screen {
        check()
        val items = ArrayList<Item>()
        val out = StringBuilder()
        var front = ""
        val seen = HashSet<String>()
        for (w in windows) { // the top window comes first
            if (w.type == AccessibilityWindowInfo.TYPE_INPUT_METHOD || w.type == AccessibilityWindowInfo.TYPE_ACCESSIBILITY_OVERLAY) continue
            val root = w.root ?: continue
            val pkg = root.packageName?.toString() ?: continue
            if (w.type != AccessibilityWindowInfo.TYPE_APPLICATION && !w.isActive) continue // status and navigation bars
            guard(pkg)
            if (front.isEmpty() || w.isActive) front = pkg
            if (pkg == packageName) { out.append("(Ultron itself is in front: open the app you need)\n"); continue }
            out.append("App: ${appName(pkg)}\n")
            walk(root, pkg, items, out, seen)
        }
        if (out.isEmpty()) out.append("(this screen shows me no buttons or text)")
        return Screen(front, PilotRules.listed(out.toString()).take(9000), items)
    }

    private fun walk(n: AccessibilityNodeInfo, pkg: String, items: MutableList<Item>, out: StringBuilder, seen: MutableSet<String>) {
        if (!n.isVisibleToUser || items.size >= 120) return
        val own = own(n)
        val use = n.isClickable || n.isEditable || n.isCheckable
        if (use || n.isScrollable) {
            val label = own.ifEmpty { if (use) inside(n) else "" }
            val kind = when { n.isEditable -> "field"; n.isCheckable -> "switch"; n.isClickable -> "button"; else -> "scroll area" }
            items.add(Item(n, label, pkg))
            out.append("#${items.size} $kind \"${PilotRules.redact(label.ifEmpty { codeName(n) })}\"")
            if (n.isPassword) out.append(" (password: only the user may fill this)")
            else if (n.isEditable && !n.text.isNullOrEmpty() && !n.isShowingHintText) out.append(" = \"${PilotRules.redact(n.text.toString().take(200))}\"")
            if (n.isCheckable) out.append(if (n.isChecked) " on" else " off")
            if (n.isSelected) out.append(" selected")
            if (!n.isEnabled) out.append(" greyed out")
            out.append('\n')
            seen.add(label)
        } else if (own.isNotEmpty() && seen.none { own in it }) {
            out.append("text \"${PilotRules.redact(own)}\"\n")
        }
        for (i in 0 until n.childCount) n.getChild(i)?.let { walk(it, pkg, items, out, seen) }
    }

    private fun own(n: AccessibilityNodeInfo): String {
        val hint = if (android.os.Build.VERSION.SDK_INT >= 26) n.hintText else null
        val words = if (n.isEditable) n.contentDescription ?: hint ?: n.text?.takeIf { n.isShowingHintText } else n.contentDescription?.takeIf { it.isNotBlank() } ?: n.text
        return words?.toString()?.replace(Regex("\\s+"), " ")?.trim()?.take(120) ?: ""
    }

    /** A row's words sit in its children. */
    private fun inside(n: AccessibilityNodeInfo, depth: Int = 0): String {
        if (depth > 4) return ""
        val parts = ArrayList<String>()
        for (i in 0 until n.childCount) {
            val c = n.getChild(i) ?: continue
            if (c.isVisibleToUser && !c.isPassword) (own(c).ifEmpty { inside(c, depth + 1) }).takeIf { it.isNotEmpty() }?.let { parts.add(it) }
        }
        return parts.joinToString(", ").take(160)
    }

    private fun codeName(n: AccessibilityNodeInfo) = n.viewIdResourceName?.substringAfterLast('/') ?: ""

    private fun appName(pkg: String) = try { packageManager.getApplicationLabel(packageManager.getApplicationInfo(pkg, 0)).toString() } catch (_: Exception) { pkg }

    private fun guard(pkg: String) {
        if (PilotRules.blocked(pkg, appName(pkg)))
            throw Stopped("I stay out of money, password and permission screens. Please do that part yourself.")
    }

    // --------------------------------------------------------------- acting
    private fun act(s: PilotRules.Step, screen: Screen): String {
        val item = if (s.cmd == "click") {
            val (at, problem) = PilotRules.pick(screen.items.map { PilotRules.redact(it.label.ifEmpty { codeName(it.node) }) }, s.id, s.text)
            screen.items[at ?: return problem]
        } else s.id?.let { screen.items.getOrNull(it - 1) ?: return "there is no #$it" }
        if (item != null && (!item.node.refresh() || !item.node.isVisibleToUser)) return "#${s.id} is gone, look again"
        if (item != null) guard(item.pkg)
        return when (s.cmd) {
            "open" -> open(s.text)
            "click" -> {
                val n = item!!.node
                if (n.isPassword) return "that is a password box: only the user may touch it"
                val label = own(n).ifEmpty { inside(n) } // as it reads now, not as it did before
                val drafted = screen.items.any { it.node.isEditable && it.node.refresh() && !it.node.isShowingHintText && !it.node.text.isNullOrBlank() && !PilotRules.enterIsSafe(it.label, codeName(it.node)) }
                if (!n.isEditable && PilotRules.risky(label, codeName(n), drafted) && !yes("Tap \"${label.ifEmpty { "a button with no name" }}\" in ${appName(item.pkg)}?"))
                    throw Stopped("Okay, I didn't do it.")
                if (n.refresh() && (press(n) || tap(n))) "tapped \"${PilotRules.redact(label)}\"" else "the tap didn't work"
            }
            "type" -> {
                val n = item!!.node
                if (n.isPassword) throw Stopped("That's a password box. Please fill it in yourself.")
                if (!PilotRules.typable(s.text)) throw Stopped("That looks like a card number. Please type it yourself.")
                if (!n.isEditable) return "#${s.id} is not a field"
                n.performAction(AccessibilityNodeInfo.ACTION_FOCUS)
                if (n.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, Bundle().apply { putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, s.text) })) "ok" else "typing didn't work"
            }
            "press" -> when (s.text) {
                "enter" -> enter()
                else -> if (performGlobalAction(when (s.text) { "back" -> GLOBAL_ACTION_BACK; "home" -> GLOBAL_ACTION_HOME; else -> GLOBAL_ACTION_NOTIFICATIONS })) "ok" else "that didn't work"
            }
            "scroll" -> {
                val target = item?.node ?: screen.items.map { it.node }.filter { it.isScrollable }.maxByOrNull { val r = Rect(); it.getBoundsInScreen(r); r.width() * r.height() }
                    ?: return "nothing scrolls here"
                val way = if (s.text == "up") AccessibilityNodeInfo.ACTION_SCROLL_BACKWARD else AccessibilityNodeInfo.ACTION_SCROLL_FORWARD
                if (!target.performAction(way)) return "it doesn't scroll further"
                // A list moves a page at a time, a web page only a fifth of one.
                if (target.className?.contains("WebView") == true) repeat(2) { SystemClock.sleep(150); target.performAction(way) }
                "ok"
            }
            else -> { SystemClock.sleep(s.text.toLong()); "ok" }
        }
    }

    private fun enter(): String {
        val f = findFocus(AccessibilityNodeInfo.FOCUS_INPUT) ?: return "no field is selected"
        guard(f.packageName?.toString() ?: "")
        if (f.isPassword) throw Stopped("That's a password box. Please finish it yourself.")
        if (!PilotRules.enterIsSafe(own(f), codeName(f)) && !yes("Press Enter in ${appName(f.packageName.toString())}? It may send this."))
            throw Stopped("Okay, I didn't send it.")
        return if (f.refresh() && f.performAction(AccessibilityNodeInfo.AccessibilityAction.ACTION_IME_ENTER.id)) "ok" else "Enter didn't work"
    }

    private fun press(n: AccessibilityNodeInfo): Boolean = n.isClickable && n.performAction(AccessibilityNodeInfo.ACTION_CLICK)

    private fun tap(n: AccessibilityNodeInfo): Boolean {
        val r = Rect()
        n.getBoundsInScreen(r)
        if (r.isEmpty) return false
        val done = SynchronousQueue<Boolean>()
        val g = GestureDescription.Builder().addStroke(GestureDescription.StrokeDescription(Path().apply { moveTo(r.exactCenterX(), r.exactCenterY()) }, 0, 60)).build()
        return dispatchGesture(g, object : GestureResultCallback() {
            override fun onCompleted(d: GestureDescription?) { done.offer(true, 1, TimeUnit.SECONDS) }
            override fun onCancelled(d: GestureDescription?) { done.offer(false, 1, TimeUnit.SECONDS) }
        }, null) && done.poll(2, TimeUnit.SECONDS) == true
    }

    private fun open(name: String): String {
        val site = Regex("""^(https?://)?([\w-]+(\.[\w-]+)+(/\S*)?)$""").find(name.trim())
        val intent = if (site != null) Intent(Intent.ACTION_VIEW, Uri.parse("https://" + site.groupValues[2])) else {
            val apps = packageManager.queryIntentActivities(Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER), 0).map { it.loadLabel(packageManager).toString() to it.activityInfo.packageName }
            val want = name.trim().lowercase()
            val (label, pkg) = apps.firstOrNull { it.first.lowercase() == want } ?: apps.filter { want in it.first.lowercase() || it.first.lowercase() in want }.maxByOrNull { it.first.length }
                ?: return "no app called \"$name\" on this phone"
            if (PilotRules.blocked(pkg, label)) throw Stopped("I stay out of money, password and permission apps. Please open $label yourself.")
            packageManager.getLaunchIntentForPackage(pkg) ?: return "$label can't be opened"
        }
        val before = SystemClock.uptimeMillis()
        try { startActivity(intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) } catch (_: Exception) { return "it didn't open" }
        while (lastEvent < before && SystemClock.uptimeMillis() - before < 4000) SystemClock.sleep(50)
        SystemClock.sleep(600)
        return "ok"
    }

    /** Waits until the screen has been quiet for a moment, 3 seconds at most. */
    private fun settle() {
        val t = SystemClock.uptimeMillis()
        SystemClock.sleep(250)
        while (SystemClock.uptimeMillis() - lastEvent < 350 && SystemClock.uptimeMillis() - t < 3000) SystemClock.sleep(50)
        check()
    }

    // --------------------------------------------------------------- asking
    private fun ask(routes: List<PilotRoute>, user: String): String {
        PilotRules.twice(routes, { SystemClock.sleep(2_000) }) { r ->
            check()
            var c: HttpURLConnection? = null
            try {
                c = URL(r.url).openConnection() as HttpURLConnection
                http = c
                c.instanceFollowRedirects = false // the key goes nowhere else
                c.connectTimeout = 8_000
                c.readTimeout = 25_000
                c.requestMethod = "POST"
                c.doOutput = true
                c.setRequestProperty("Content-Type", "application/json")
                c.setRequestProperty("Authorization", "Bearer ${r.key}")
                val messages = JSONArray().put(JSONObject().put("role", "system").put("content", PilotRules.PROMPT)).put(JSONObject().put("role", "user").put("content", user))
                val body = JSONObject(r.body.toString()).put("messages", messages).put("stream", false)
                c.outputStream.use { it.write(body.toString().toByteArray()) }
                if (c.responseCode != 200) return@twice null
                val text = JSONObject(c.inputStream.bufferedReader().readText()).getJSONArray("choices").getJSONObject(0).getJSONObject("message").optString("content")
                val plain = text.replace(Regex("(?s)<think>.*?</think>"), "").trim()
                if (plain.isNotEmpty() && plain != "null") return@twice plain
            } catch (_: Exception) {
                // this one is busy or away: the next one answers
            } finally {
                http = null
                c?.disconnect()
            }
            null
        }?.let { return it }
        check()
        throw Stopped("None of my AIs answered. Try again in a moment.")
    }

    /** Your yes, on Ultron's own bar. No answer in 30 seconds means no. */
    private fun yes(question: String): Boolean {
        show(question, listOf("No", "Yes"))
        val ok = answers.poll(30, TimeUnit.SECONDS) == true
        check()
        return ok
    }

    // -------------------------------------------------------------- the bar
    @SuppressLint("SetTextI18n")
    private fun show(text: String, buttons: List<String>?) = main.post {
        val d = resources.displayMetrics.density
        fun px(v: Int) = (v * d).toInt()
        val manager = getSystemService(WindowManager::class.java)
        val box = bar ?: LinearLayout(this).apply {
            gravity = Gravity.CENTER_VERTICAL
            setPadding(px(16), px(8), px(8), px(8))
            background = GradientDrawable().apply { setColor(Color.parseColor("#F0170808")); cornerRadius = 24 * d; setStroke(px(1), Color.parseColor("#FF3A3A")) }
            filterTouchesWhenObscured = true // no other app may cover the question
            val p = WindowManager.LayoutParams(resources.displayMetrics.widthPixels - px(24), WindowManager.LayoutParams.WRAP_CONTENT, WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY,
                WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN, PixelFormat.TRANSLUCENT)
            p.gravity = Gravity.TOP
            p.y = px(40)
            try { manager.addView(this, p) } catch (_: Exception) { return@post }
            bar = this
        }
        box.removeAllViews()
        box.addView(TextView(this).apply { this.text = "Ultron: $text"; setTextColor(Color.WHITE); textSize = 14f; maxLines = 4 }, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        for (b in buttons ?: emptyList()) box.addView(Button(this).apply {
            this.text = b
            isAllCaps = false
            filterTouchesWhenObscured = true
            setOnClickListener { if (b == "STOP") halt("You pressed STOP, so I stopped.") else answers.offer(b == "Yes") }
        })
    }

    private fun hide() {
        bar?.let { try { getSystemService(WindowManager::class.java).removeView(it) } catch (_: Exception) {} }
        bar = null
    }

    companion object {
        const val ROUNDS = 25 // screens looked at per request
        @Volatile var on: PilotService? = null
    }
}
