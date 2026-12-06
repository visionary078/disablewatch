package com.seenext.phonehub

import org.json.JSONObject

/** Builds a short display label from the gateway's structured intent, without keeping the transcript. */
internal object PhoneCommand {
    fun label(payload: JSONObject): String {
        val understanding = payload.optJSONObject("understanding")
        val task = payload.optJSONObject("task")
        if (task?.optString("decision") == "cancel" || understanding?.optString("label") == "先停下") return "停止寻找"
        if (understanding == null) return task?.optString("command").orEmpty().trim().take(32)
        if (understanding.optString("kind") != "task") return ""

        val detail = understanding.optString("detail").trim().take(12)
        if (detail.isNotEmpty()) return "识别$detail"
        val target = payload.optJSONObject("result")?.optString("target").orEmpty().trim().take(20)
            .takeUnless { it in setOf("未确定", "无", "未知", "目标", "目标商品") }.orEmpty()
        val summary = understanding.optString("summary").trim().take(32)
        return when (task?.optString("intent")) {
            "find_product" -> if (target.isNotEmpty()) "寻找$target" else summary.ifEmpty { "找商品" }
            "find_entrance" -> "寻找入口"
            "find_cashier" -> "寻找收银台"
            "read_price" -> "识别价格"
            "avoid_obstacle" -> "查看障碍"
            "guide_way" -> summary.ifEmpty { "指路" }
            else -> summary.ifEmpty { understanding.optString("label").trim().take(32) }
        }
    }
}
