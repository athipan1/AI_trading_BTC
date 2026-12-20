package org.aitrading.gateway.prototype

import org.junit.Assert.assertEquals
import org.junit.Test

class PublisherReferenceTest {
    @Test fun referencesNeverAuthorize() {
        val play = "738f0a30a04d3c8a1be304af18d0779bcf3ea88fb60808f657a3521861c2ebf9"
        val github = "b6da01480eefd5fbf2cd3771b8d1021ec791304bdd6c4bf41d3faabad48ee5e1"
        assertEquals("PLAY_REFERENCE_MATCH (NOT TRUSTED)", PublisherReference.classify(play))
        assertEquals("PUBLIC_TEST_KEY (NOT TRUSTED)", PublisherReference.classify(github))
        for (bad in listOf("", play.uppercase(), play + "0", "0".repeat(64))) {
            assertEquals("UNKNOWN_REFERENCE (NOT TRUSTED)", PublisherReference.classify(bad))
        }
    }
}
