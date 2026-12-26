package com.yunzhi.workbench.protocol

import com.google.gson.Gson
import com.google.gson.GsonBuilder
import com.google.gson.JsonObject
import java.util.Locale

data class ParsedCapture(
    val token: String = "",
    val tokenMasked: String = "",
    val deviceId: String = "",
    val deviceName: String = "",
    val appVersion: String = "",
    val sysVersion: String = "",
    val userAgent: String = "",
    val captureUrl: String = "",
    val captureBase: String = "",
    val captureApi: String = "",
    val rawJson: String = "",
) {
    val hasToken: Boolean get() = token.isNotBlank()
}

/**
 * Mirrors Python `push.parse_capture_text`: supports full request.json,
 * cURL commands (`-H` / `--header`), raw HTTP headers, or a bare ACCESS_TOKEN.
 */
object CaptureParser {
    private val gson: Gson = GsonBuilder().disableHtmlEscaping().create()
    private val headerKeys = setOf(
        "token", "deviceid", "devicename", "version", "sysversion", "user-agent",
    )
    private val curlHeaderRegex = Regex("""(?:-H|--header)\s+(?:'([^']*)'|"([^"]*)")""")
    private val urlRegex = Regex("""https?://[^\s'"\\]+""")

    fun maskToken(token: String): String {
        val t = token.trim()
        return if (t.length > 10) "${t.take(4)}…${t.takeLast(4)}" else "*".repeat(t.length)
    }

    fun parse(raw: String): Result<ParsedCapture> {
        val text = raw.removePrefix("\uFEFF").trim()
        if (text.isEmpty()) {
            return Result.failure(IllegalArgumentException("抓包内容为空：请粘贴 request.json、cURL、请求头，或只填 ACCESS_TOKEN"))
        }
        if (text.startsWith("{")) {
            return try {
                val obj = gson.fromJson(text, JsonObject::class.java)
                    ?: return Result.failure(IllegalArgumentException("抓包 JSON 根节点必须为对象"))
                Result.success(fromJsonObject(obj, text))
            } catch (exc: Exception) {
                Result.failure(IllegalArgumentException("抓包 JSON 解析失败: ${exc.message}"))
            }
        }
        if (text.startsWith("[")) {
            return Result.failure(IllegalArgumentException("抓包 JSON 根节点必须为对象，不能是数组"))
        }

        val headers = LinkedHashMap<String, String>()
        for (match in curlHeaderRegex.findAll(text)) {
            val line = match.groups[1]?.value ?: match.groups[2]?.value ?: ""
            val colon = line.indexOf(':')
            if (colon > 0) {
                headers[line.substring(0, colon).trim()] = line.substring(colon + 1).trim()
            }
        }
        if (headers.isEmpty()) {
            for (line in text.lineSequence()) {
                val colon = line.indexOf(':')
                if (colon <= 0) continue
                val k = line.substring(0, colon).trim()
                if (k.lowercase(Locale.US) in headerKeys) {
                    headers[k] = line.substring(colon + 1).trim().trim('\'', '"')
                }
            }
        }
        if (headers.isNotEmpty()) {
            val obj = JsonObject()
            val hdrObj = JsonObject()
            headers.forEach { (k, v) -> hdrObj.addProperty(k, v) }
            obj.add("headers", hdrObj)
            urlRegex.find(text)?.value?.let { obj.addProperty("url", it) }
            return Result.success(fromJsonObject(obj, gson.toJson(obj)))
        }

        val parts = text.split(Regex("\\s+")).filter { it.isNotBlank() }
        if (parts.size == 1) {
            val tok = text.trim('\'', '"')
            val isUrl = tok.startsWith("http://", ignoreCase = true) || tok.startsWith("https://", ignoreCase = true)
            if (!isUrl && tok.length >= 8 && !tok.startsWith("{") && !tok.startsWith("[")) {
                val obj = JsonObject().apply {
                    add("headers", JsonObject().apply { addProperty("token", tok) })
                }
                return Result.success(
                    ParsedCapture(
                        token = tok,
                        tokenMasked = maskToken(tok),
                        rawJson = gson.toJson(obj),
                    ),
                )
            }
        }
        return Result.failure(IllegalArgumentException("无法识别抓包内容：请粘贴 request.json / cURL / 请求头，或只填 ACCESS_TOKEN"))
    }

    private fun fromJsonObject(obj: JsonObject, rawJson: String): ParsedCapture {
        val hdrObj = obj.optObject("headers") ?: obj
        val low = HashMap<String, String>()
        for ((k, v) in hdrObj.entrySet()) {
            if (v != null && !v.isJsonNull && v.isJsonPrimitive) {
                low[k.lowercase(Locale.US)] = v.asString.trim()
            }
        }
        val tok = low["token"].orEmpty()
        val url = obj.optString("url")
        val mApiIdx = url.indexOf("/m-api/", ignoreCase = true)
        val apiIdx = if (mApiIdx >= 0) mApiIdx else url.indexOf("/api/", ignoreCase = true)
        val markerLen = if (mApiIdx >= 0) "/m-api/".length else "/api/".length
        val capBase = if (apiIdx >= 0) url.substring(0, apiIdx + markerLen) else ""
        val capApi = if (apiIdx >= 0) url.substring(apiIdx + markerLen).trimStart('/') else ""
        return ParsedCapture(
            token = tok,
            tokenMasked = maskToken(tok),
            deviceId = low["deviceid"].orEmpty(),
            deviceName = low["devicename"].orEmpty(),
            appVersion = low["version"].orEmpty(),
            sysVersion = low["sysversion"].orEmpty().removePrefix("Android_"),
            userAgent = low["user-agent"].orEmpty(),
            captureUrl = url,
            captureBase = capBase,
            captureApi = capApi,
            rawJson = rawJson,
        )
    }
}
