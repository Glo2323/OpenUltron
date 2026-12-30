package com.ultron.phone

import android.app.Notification
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class NoticeRulesTest {
    @Test fun leavesOutWhatIsNotNews() {
        assertTrue(NoticeRules.worthReading(0, null))
        assertTrue(NoticeRules.worthReading(Notification.FLAG_AUTO_CANCEL, Notification.CATEGORY_MESSAGE))
        for (f in listOf(Notification.FLAG_ONGOING_EVENT, Notification.FLAG_FOREGROUND_SERVICE, Notification.FLAG_GROUP_SUMMARY)) assertFalse("$f", NoticeRules.worthReading(f or Notification.FLAG_AUTO_CANCEL, null))
        for (c in listOf(Notification.CATEGORY_TRANSPORT, Notification.CATEGORY_PROGRESS, Notification.CATEGORY_SERVICE)) assertFalse(c, NoticeRules.worthReading(0, c))
    }

    @Test fun keepsLoginCodesQuiet() {
        for (t in listOf("123456 is your OTP", "Your code: 4821", "G-482913 is your Google verification code", "आपका ओटीपी 482913 है")) assertTrue(t, NoticeRules.hasCode(t))
        for (t in listOf("Dinner at 8?", "Your parcel 482913 has left", "Your promo code gives 20% off")) assertFalse(t, NoticeRules.hasCode(t))
    }

    @Test fun knowsWhatAndroidHides() {
        for (p in listOf("Sensitive notification content hidden", "संवेदनशील जानकारी वाली सूचना का कॉन्टेंट छिपा है")) {
            assertTrue(p, NoticeRules.isHidden(p, p, emptyList()))
            assertTrue(p, NoticeRules.isHidden(p, "in another language", listOf(""))) // a chat: its sender has no name
            assertFalse(p, NoticeRules.isHidden("Dinner at 8?", p, listOf("Ravi")))
        }
        assertFalse("an older Android has no such text", NoticeRules.isHidden("", "", emptyList()))
        assertFalse("your own message has no sender", NoticeRules.isHidden("On my way", "", listOf(null)))
    }
}
