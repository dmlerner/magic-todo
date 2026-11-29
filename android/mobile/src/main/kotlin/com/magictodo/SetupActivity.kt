package com.magictodo

import android.app.Activity
import android.os.Bundle
import android.view.Gravity
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import com.magictodo.core.ServerConfig

/** Manual fallback: paste the two addresses and the token (~/.config/magic-todo/token). */
class SetupActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        WindowCompat.setDecorFitsSystemWindows(window, false)
        val prefs = Prefs(this)
        val cur = prefs.config()
        fun field(hint: String, value: String) = EditText(this).apply {
            setHint(hint); setText(value); setTextColor(0xFFFFFFFF.toInt()); setHintTextColor(0xFF888888.toInt())
            setSingleLine(); tag = hint
        }
        val tailnet = field("Tailnet address", cur.tailnetUrl)
        val lan = field("LAN address", cur.lanUrl)
        val token = field("Token", cur.token)
        val save = Button(this).apply { text = "Save" }
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(0xFF000000.toInt())
            gravity = Gravity.CENTER_VERTICAL
            val pad = (24 * resources.displayMetrics.density).toInt()
            setPadding(pad, pad, pad, pad)
            addView(TextView(context).apply {
                text = "Server for To-do"; textSize = 20f; setTextColor(0xFFC8F169.toInt())
            })
            addView(TextView(context).apply {
                text = "Paste the token from ~/.config/magic-todo/token on the desktop."
                setTextColor(0xFFBBBBBB.toInt())
            })
            addView(tailnet); addView(lan); addView(token); addView(save)
        }
        ViewCompat.setOnApplyWindowInsetsListener(root) { v, insets ->
            val i = insets.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.ime())
            v.setPadding(v.paddingLeft, i.top, v.paddingRight, i.bottom)
            insets
        }
        setContentView(root)
        save.setOnClickListener {
            val c = ServerConfig(tailnet.text.toString().trim(), lan.text.toString().trim(), token.text.toString().trim())
            if (c.token.isBlank() || !ServerConfig.isAllowed(c.tailnetUrl) || !ServerConfig.isAllowed(c.lanUrl)) {
                Toast.makeText(this, "Need a token and addresses on the known hosts", Toast.LENGTH_LONG).show()
            } else {
                prefs.save(c)
                setResult(RESULT_OK)
                finish()
            }
        }
    }
}
