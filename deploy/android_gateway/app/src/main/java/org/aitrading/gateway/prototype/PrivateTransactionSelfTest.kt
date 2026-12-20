package org.aitrading.gateway.prototype

import android.os.Binder
import android.os.IBinder
import android.os.Parcel
import android.os.ParcelFileDescriptor
import android.os.Process

internal object PrivateTransactionSelfTest {
    fun run(): String {
        val results = mutableListOf<String>()
        var calls = 0
        val endpoint = PrivateDiagnosticEndpoint { calls++; "SYNTHETIC_OWNER_TEST" }
        val owner = Process.myUid()
        fun record(name: String, test: () -> Boolean) {
            val result = try { if (test()) "PASS" else "FAILED" } catch (_: Exception) { "UNVERIFIED" }
            results.add("$name: $result")
        }
        fun exercise(code: Int = IBinder.FIRST_CALL_TRANSACTION, flags: Int = 0,
                     hasReply: Boolean = true, expected: Boolean = false,
                     fill: (Parcel) -> Unit = {}): Boolean {
            val data = Parcel.obtain()
            val reply = if (hasReply) Parcel.obtain() else null
            val before = calls
            try {
                fill(data)
                data.setDataPosition(0)
                val accepted = endpoint.onTransact(code, data, reply, flags)
                if (accepted != expected || calls != before + (if (expected) 1 else 0)) return false
                if (!expected) return reply == null || reply.dataSize() == 0
                requireNotNull(reply).setDataPosition(0)
                reply.readException()
                return reply.readString() == "SYNTHETIC_OWNER_TEST" && reply.dataAvail() == 0
            } finally { data.recycle(); reply?.recycle() }
        }
        record("Owner UID context") { Binder.getCallingUid() == owner }
        record("Simulated foreign UID policy only") {
            !PrivateTransactionPolicy.accepts(if (owner == 0) 1 else 0, owner, 1, true, 0, 0, false)
        }
        record("Valid owner") { exercise(expected = true) }
        record("Wrong code") { exercise(code = 2) }
        record("Unexpected payload") { exercise { it.writeInt(1) } }
        record("Invalid flags") { exercise(flags = IBinder.FLAG_ONEWAY) }
        record("Null reply") { exercise(hasReply = false) }
        record("File descriptor payload") {
            val pipe = ParcelFileDescriptor.createPipe()
            try {
                exercise { p -> p.writeFileDescriptor(pipe[0].fileDescriptor); check(p.hasFileDescriptors()) }
            } finally { try { pipe[0].close() } finally { pipe[1].close() } }
        }
        record("Recovery after rejection") { exercise(expected = true) }
        val overall = if (results.all { it.endsWith(": PASS") }) "PASS" else "NOT_PASS"
        return "Owner local dispatch self-test: $overall\n" + results.joinToString("\n") +
            "\nKernel Binder transport: UNVERIFIED\nDeployment: BLOCKED"
    }
}
