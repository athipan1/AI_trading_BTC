package org.aitrading.gateway.prototype

import android.util.AtomicFile
import java.io.File
import java.util.UUID

internal object KernelEvidence {
    const val ACTION_PREFIX = "org.aitrading.gateway.prototype.PRIVATE_EVIDENCE."
    fun sessionFromAction(action: String?): String? = action?.takeIf { it.startsWith(ACTION_PREFIX) }
        ?.removePrefix(ACTION_PREFIX)?.takeIf(::validSession)
    const val MAX = 8192
    fun validSession(id: String): Boolean = runCatching { UUID.fromString(id).toString() == id }.getOrDefault(false)
    fun reasons(caller: Int, owner: Int, code: Int, reply: Boolean, flags: Int, size: Int, fd: Boolean): String =
        listOfNotNull(
            "UID".takeIf { caller != owner }, "CODE".takeIf { code != 1 },
            "NULL_REPLY".takeIf { !reply }, "FLAGS".takeIf { flags != 0 },
            "SIZE".takeIf { size != 0 }, "FD".takeIf { fd }
        ).joinToString(",").ifEmpty { "NONE" }
    private fun file(dir: File, id: String): AtomicFile {
        require(validSession(id))
        return AtomicFile(File(dir, "kernel-evidence-$id.txt"))
    }
    @Synchronized fun append(dir: File, id: String, line: String) {
        val f = file(dir, id)
        val old = read(dir, id)
        val next = old + line + "\n"
        if (next.toByteArray().size > MAX) return
        val out = f.startWrite()
        try { out.write(next.toByteArray()); f.finishWrite(out) }
        catch (e: Exception) { f.failWrite(out); throw e }
    }
    fun read(dir: File, id: String): String {
        val f = file(dir, id)
        return try {
            f.openRead().use { input ->
                val bytes = ByteArray(MAX + 1)
                var count = 0
                while (count < bytes.size) {
                    val n = input.read(bytes, count, bytes.size - count)
                    if (n <= 0) break
                    count += n
                }
                require(count <= MAX)
                String(bytes, 0, count, Charsets.UTF_8)
            }
        } catch (_: java.io.FileNotFoundException) { "" }
    }
}
