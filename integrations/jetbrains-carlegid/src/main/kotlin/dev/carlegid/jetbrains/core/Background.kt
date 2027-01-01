package dev.carlegid.jetbrains.core

import com.intellij.util.concurrency.AppExecutorUtil

/** Runs a blocking task (engine request, answer stream) on the IDE's shared background pool, never on the EDT. */
fun background(task: () -> Unit) {
    AppExecutorUtil.getAppExecutorService().execute(Runnable(task))
}
