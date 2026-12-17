package es.secre.domain

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class PublicDomainsTest {
    @Test fun everyListedDomain() {
        val all = "gmail.com googlemail.com hotmail.com hotmail.es outlook.com outlook.es live.com msn.com " +
            "yahoo.com yahoo.es icloud.com me.com aol.com gmx.com gmx.es proton.me protonmail.com"
        for (d in all.split(" ")) assertTrue(d, PublicDomains.contains(d))
        assertEquals(17, PublicDomains.all.size)
    }

    @Test fun caseAtSignAndWhitespaceTolerant() {
        assertTrue(PublicDomains.contains("@Gmail.com"))
        assertTrue(PublicDomains.contains(" GMAIL.COM "))
    }

    @Test fun otherDomainsAreNot() {
        assertFalse(PublicDomains.contains("super.es"))
        assertFalse(PublicDomains.contains("mail.gmail.com"))
        assertFalse(PublicDomains.contains(""))
    }

    @Test fun domainOfAddress() {
        assertEquals("super.es", PublicDomains.domainOf(" Ofertas@Super.es "))
        assertEquals("b.com", PublicDomains.domainOf("a@b@b.com"))
        assertEquals(null, PublicDomains.domainOf("sin-arroba"))
    }
}
