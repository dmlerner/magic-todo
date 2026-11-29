package com.magictodo

import android.content.Context
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper
import com.magictodo.core.Outbox
import com.magictodo.core.SqlDb

/** The outbox table in the app's own database (private storage, not backed up: it holds what Alex typed). */
private class Helper(context: Context) : SQLiteOpenHelper(context, "outbox.db", null, 1) {
    override fun onCreate(db: SQLiteDatabase) {}   // Outbox creates its table itself (the JVM tests share that code)
    override fun onUpgrade(db: SQLiteDatabase, o: Int, n: Int) {}
}

private class AndroidDb(private val db: SQLiteDatabase) : SqlDb {
    override fun exec(sql: String, vararg args: Any?) = db.execSQL(sql, args.map { it }.toTypedArray())
    override fun query(sql: String, vararg args: Any?): List<List<Any?>> =
        db.rawQuery(sql, args.map { it.toString() }.toTypedArray()).use { c ->
            val out = ArrayList<List<Any?>>()
            while (c.moveToNext()) out += (0 until c.columnCount).map {
                when (c.getType(it)) {
                    android.database.Cursor.FIELD_TYPE_INTEGER -> c.getLong(it)
                    android.database.Cursor.FIELD_TYPE_NULL -> null
                    else -> c.getString(it)
                }
            }
            out
        }
}

object Outboxes {
    @Volatile private var instance: Outbox? = null

    fun get(context: Context): Outbox = instance ?: synchronized(this) {
        instance ?: Outbox(AndroidDb(Helper(context.applicationContext).writableDatabase)).also { instance = it }
    }
}
