package org.aitrading.gateway.prototype

// Upstream termux/termux-app TermuxConstants.java, blob 534936ffcab7d6b36fb12f847ff6fdaf43ac69a6.
// Classification only: not a publisher pin or proof of current Play signing authority.
internal object PublisherReference {
    fun classify(digest: String): String = when (digest) {
        "738f0a30a04d3c8a1be304af18d0779bcf3ea88fb60808f657a3521861c2ebf9" ->
            "PLAY_REFERENCE_MATCH (NOT TRUSTED)"
        "b6da01480eefd5fbf2cd3771b8d1021ec791304bdd6c4bf41d3faabad48ee5e1" ->
            "PUBLIC_TEST_KEY (NOT TRUSTED)"
        else -> "UNKNOWN_REFERENCE (NOT TRUSTED)"
    }
}
