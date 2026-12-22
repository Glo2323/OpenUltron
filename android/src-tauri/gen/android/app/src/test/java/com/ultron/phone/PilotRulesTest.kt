package com.ultron.phone

import com.ultron.phone.PilotRules.Step
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class PilotRulesTest {
    @Test fun readsCommands() {
        assertEquals(Step("open", null, "Clock"), PilotRules.parse("open \"Clock\""))
        assertEquals(Step("click", 12), PilotRules.parse("`click #12`"))
        assertEquals(Step("type", 3, "say \"hi\" #9"), PilotRules.parse("type #3 \"say \\\"hi\\\" #9\""))
        assertEquals(Step("scroll", 4, "up"), PilotRules.parse("scroll up #4"))
        assertEquals(Step("wait", null, "3000"), PilotRules.parse("wait 90000"))
        for (junk in listOf("I will click #3", "click", "press power", "type \"x\"", "")) assertNull(junk, PilotRules.parse(junk))
    }

    @Test fun asksBeforeRiskyTaps() {
        for (l in listOf("Send", "Buy now", "Delete chat", "Allow", "Pay ₹500", "भेजें")) assertTrue(l, PilotRules.risky(l, ""))
        assertTrue(PilotRules.risky("", "")) // a button with no name at all
        assertTrue(PilotRules.risky("Enviar", "com.chat:id/send_button"))
        assertTrue(PilotRules.risky("", "com.chat:id/btnSend"))
        for (l in listOf("Search", "Alarm", "Settings", "Sender name", "Next")) assertFalse(l, PilotRules.risky(l, ""))
        for (l in listOf("Like asha's post", "Comment on Asha’s post", "Comment")) assertFalse(l, PilotRules.risky(l, ""))
        for (l in listOf("Post", "Post comment", "Delete Asha's post", "Share Asha's post")) assertTrue(l, PilotRules.risky(l, ""))
        assertTrue(PilotRules.risky("Comment", "", drafted = true)) // now it would publish
        assertTrue(PilotRules.enterIsSafe("Search settings", ""))
        assertFalse(PilotRules.enterIsSafe("Message", "com.chat:id/entry"))
    }

    @Test fun typedTextMayRunOverSeveralLines() {
        val got = PilotRules.commands("type #4 \"one\ntwo\"\npress enter").map { PilotRules.parse(it) }
        assertEquals(listOf(PilotRules.Step("type", 4, "one\ntwo"), PilotRules.Step("press", null, "enter")), got)
        assertEquals(listOf(null), PilotRules.commands("type #4 \"one\npress enter").map { PilotRules.parse(it) })
    }

    @Test fun tapsByNameNotByGuess() {
        val keys = listOf("clear", "delete", "3", "0", "", "Share", "Share")
        assertEquals(PilotRules.Step("click", null, "plus"), PilotRules.parse("click \"plus\""))
        assertEquals(2, PilotRules.pick(keys, null, "3").first)
        assertEquals(0, PilotRules.pick(keys, null, "Clear").first)
        assertEquals(null, PilotRules.pick(keys, 3, "").first) // "#3": the key 3, or the third one? Say its name
        assertEquals(4, PilotRules.pick(keys, 5, "").first) // no name: the number will do
        assertEquals(null, PilotRules.pick(keys, 2, "Like Sam's post").first) // not here: never tap something else
        assertEquals(null, PilotRules.pick(keys, null, "Share").first)
        assertEquals(6, PilotRules.pick(keys, 7, "Share").first)
    }

    @Test fun namedButtonsHaveNoNumberToGuess() {
        assertEquals("App: X\n#1 scroll area \"Feed\"\nbutton \"Like\"\n#3 button \"Share\"\n#4 button \"Share\"\n#5 button \"\"\n#6 field \"Comment\"\nswitch \"Wi-Fi\" on",
            PilotRules.listed("App: X\n#1 scroll area \"Feed\"\n#2 button \"Like\"\n#3 button \"Share\"\n#4 button \"Share\"\n#5 button \"\"\n#6 field \"Comment\"\n#7 switch \"Wi-Fi\" on"))
    }

    @Test fun carriesOnWhileTheButtonsStay() {
        assertTrue(PilotRules.sameControls(listOf("5", "plus", "4", "equals"), listOf("5", "plus", "4", "equals")))
        assertFalse(PilotRules.sameControls(listOf("Comment", "Share"), listOf("Add a comment", "Post", "Share")))
        assertFalse(PilotRules.sameControls(listOf("", ""), listOf("", ""))) // buttons without names prove nothing
    }

    @Test fun staysOutOfMoneyAndPasswordApps() {
        for (p in listOf("com.phonepe.app", "com.google.android.apps.nbu.paisa.user", "net.one97.paytm", "com.sbi.lotusintouch", "com.snapwork.hdfc",
            "com.google.android.apps.authenticator2", "com.x8bit.bitwarden", "com.google.android.permissioncontroller", "com.samsung.android.spay"))
            assertTrue(p, PilotRules.blocked(p))
        assertTrue(PilotRules.blocked("com.some.app", "My Bank"))
        for (p in listOf("com.android.settings", "com.google.android.deskclock", "com.whatsapp", "com.android.vending", "com.google.android.youtube"))
            assertFalse(p, PilotRules.blocked(p))
    }

    @Test fun hidesCodesAndCards() {
        assertEquals("Your code is [hidden]", PilotRules.redact("Your code is 482 913"))
        assertEquals("Visa [hidden]", PilotRules.redact("Visa 4111 1111 1111 1111"))
        assertEquals("Meeting at 10:30, room 204", PilotRules.redact("Meeting at 10:30, room 204"))
        assertFalse(PilotRules.typable("4111111111111111"))
        assertTrue(PilotRules.typable("I'll be there at 8"))
    }

    @Test fun asksEveryAiASecondTimeBeforeGivingUp() {
        val asked = mutableListOf<String>()
        fun run(answers: List<String?>): String? { asked.clear(); return PilotRules.twice(listOf("a", "b"), { asked += "pause" }) { r -> asked += r; answers[asked.count { it != "pause" } - 1] } }
        assertEquals("ok", run(listOf("ok")))
        assertEquals(listOf("a"), asked)
        assertEquals("ok", run(listOf(null, null, "ok")))
        assertEquals(listOf("a", "b", "pause", "a"), asked)
        assertEquals(null, run(listOf(null, null, null, null)))
        assertEquals(5, asked.size)
        assertEquals(null, PilotRules.twice(emptyList<String>(), { error("no pause") }) { "x" })
    }

    @Test fun aResultMustBeOnTheScreen() {
        val wrong = "App: Calculator\ntext \"55\"\nbutton \"9\"\nbutton \"4\""
        assertEquals("9", PilotRules.unproved("5 + 4 = 9", wrong))
        assertEquals("9", PilotRules.unproved("5 plus 4 is 9.", wrong))
        assertEquals(null, PilotRules.unproved("5 + 4 = 9", wrong.replace("55", "9")))
        assertEquals(null, PilotRules.unproved("12 times 30 equals 1,360.", "text \"= 1360\""))
        assertEquals(null, PilotRules.unproved("Liked 2 posts.", "text \"Photogram\""))
        assertEquals(null, PilotRules.unproved("Settings is open.", wrong))
    }
}
