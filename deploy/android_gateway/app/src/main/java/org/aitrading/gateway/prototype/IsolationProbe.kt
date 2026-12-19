package org.aitrading.gateway.prototype

import android.content.Context
import android.os.Process
import android.system.ErrnoException
import android.system.Os
import android.system.OsConstants
import java.io.File

internal enum class ProbeResult { DENIED, OPENED_UNEXPECTED, UNVERIFIED }

internal data class OpenEvidence(val result: ProbeResult, val errno: String)
internal data class NamespaceEvidence(
    val localPath: String,
    val localOwner: String,
    val localAliasOwners: String,
    val negativeControl: String,
    val primary: OpenEvidence,
    val alternate: OpenEvidence,
    val peerRoots: String,
    val namespace: String,
    val mounts: String
)

/** Fixed synthetic paths only. No cross-UID bytes are read. ENOENT is never a pass. */
internal object IsolationProbe {
    private const val termux = "com.termux"
    private const val gateway = "org.aitrading.gateway.prototype"
    private const val marker = "files/home/.btc-gateway-isolation-canary"
    private val roots = listOf("/data/data", "/data/user/0")

    private fun errorName(errno: Int): String = when (errno) {
        OsConstants.ENOENT -> "ENOENT"
        OsConstants.EACCES -> "EACCES"
        OsConstants.EPERM -> "EPERM"
        else -> "ERRNO_$errno"
    }

    private fun openEvidence(path: String): OpenEvidence = try {
        val fd = Os.open(path, OsConstants.O_RDONLY or OsConstants.O_NOFOLLOW or OsConstants.O_NONBLOCK, 0)
        Os.close(fd)
        OpenEvidence(ProbeResult.OPENED_UNEXPECTED, "NONE")
    } catch (e: ErrnoException) {
        val result = if (e.errno == OsConstants.EACCES || e.errno == OsConstants.EPERM) {
            ProbeResult.DENIED
        } else {
            ProbeResult.UNVERIFIED
        }
        OpenEvidence(result, errorName(e.errno))
    } catch (_: Exception) {
        OpenEvidence(ProbeResult.UNVERIFIED, "OTHER")
    }

    private fun statEvidence(path: String): String = try {
        "VISIBLE(uid=${Os.stat(path).st_uid})"
    } catch (e: ErrnoException) {
        errorName(e.errno)
    } catch (_: Exception) {
        "UNVERIFIED"
    }

    private fun ownerEvidence(path: String, localPath: String, roundTrip: Boolean): String = try {
        val s = Os.lstat(path)
        val local = Os.lstat(localPath)
        val regular = OsConstants.S_ISREG(s.st_mode)
        val privateMode = (s.st_mode and 63) == 0
        val valid = roundTrip && regular && privateMode && s.st_uid == Process.myUid() &&
            s.st_size == 60L && s.st_nlink == 1L &&
            s.st_dev == local.st_dev && s.st_ino == local.st_ino
        if (valid) "VERIFIED(uid=${s.st_uid},bytes=${s.st_size})" else "UNVERIFIED"
    } catch (_: Exception) {
        "UNVERIFIED"
    }

    private fun mountEvidence(): String = try {
        val allowed = roots.flatMap { listOf(it, "$it/$gateway") }.toSet()
        File("/proc/self/mountinfo").useLines { lines ->
            lines.mapNotNull { line ->
                val parts = line.split(" - ", limit = 2)
                val path = parts.getOrNull(0)?.split(' ')?.getOrNull(4)
                val fs = parts.getOrNull(1)?.substringBefore(' ')
                if (path != null && path in allowed && fs != null && fs.matches(Regex("[a-zA-Z0-9_.-]+"))) "$path:$fs" else null
            }.take(16).toList().joinToString("; ").ifEmpty { "NO_MATCH" }
        }
    } catch (_: Exception) { "UNVERIFIED" }

    fun collect(context: Context, roundTrip: Boolean): NamespaceEvidence {
        val local = File(context.noBackupFilesDir, "synthetic-canary.bin")
        val negative = File(context.noBackupFilesDir, ".namespace-negative-control-v4")
        val ns = try {
            Os.readlink("/proc/self/ns/mnt").takeIf { it.matches(Regex("mnt:\\[[0-9]+\\]")) } ?: "UNVERIFIED"
        } catch (_: Exception) { "UNVERIFIED" }
        return NamespaceEvidence(
            local.absolutePath,
            ownerEvidence(local.absolutePath, local.absolutePath, roundTrip),
            roots.joinToString("; ") { root ->
                ownerEvidence("$root/$gateway/no_backup/synthetic-canary.bin", local.absolutePath, roundTrip)
            },
            openEvidence(negative.absolutePath).let { "${it.result}/${it.errno}" },
            openEvidence("${roots[0]}/$termux/$marker"),
            openEvidence("${roots[1]}/$termux/$marker"),
            roots.joinToString("; ") { statEvidence("$it/$termux") },
            ns,
            mountEvidence()
        )
    }
}
