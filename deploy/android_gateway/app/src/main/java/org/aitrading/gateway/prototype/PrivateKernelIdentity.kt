package org.aitrading.gateway.prototype

internal object PrivateKernelIdentity {
    fun matches(value: String?, uid: Int, pid: Int): Boolean {
        val fields = value?.split(":") ?: return false
        return uid >= 0 && pid > 0 && fields.size == 5 && fields[0] == "SYNTHETIC_KERNEL" &&
            fields[1].toIntOrNull() == uid && fields[2].toIntOrNull() == pid &&
            fields[3].toIntOrNull() == uid &&
            fields[4].toIntOrNull()?.let { it > 0 && it != pid } == true
    }
}

/** One process-wide lease; timeout does not release a running worker. */
internal class PrivateKernelLease {
    private var active = false
    private var worker = false
    private var finished = false

    @Synchronized fun acquire(): Boolean {
        if (active) return false
        active = true
        worker = false
        finished = false
        return true
    }
    @Synchronized fun startWorker(): Boolean {
        if (!active || finished || worker) return false
        worker = true
        return true
    }
    @Synchronized fun finishSession() {
        finished = true
        if (!worker) active = false
    }
    @Synchronized fun finishWorker() {
        worker = false
        if (finished) active = false
    }
}
