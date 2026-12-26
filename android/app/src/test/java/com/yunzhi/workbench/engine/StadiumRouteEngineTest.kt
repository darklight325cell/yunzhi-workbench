package com.yunzhi.workbench.engine

import com.google.gson.JsonArray
import com.yunzhi.workbench.protocol.SessionBundleBuilder
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.util.Locale

class StadiumRouteEngineTest {
    @Test
    fun generatesValidRoutesAndEnforcesCausalityT1AndOuterPace() {
        val baseEpoch = SessionBundleBuilder.parseEpochCn("2026-12-26 10:00:00")

        // 1) Verify T1 free-run produces EMPTY manageOrder & recodeDislikes == "0"
        val t1Route = StadiumRouteEngine.generate(
            RunParams(distanceM = 2000.0, raType = "T1", selectCheckpoints = 0, seed = 303),
            startEpochS = baseEpoch,
        )
        assertTrue("T1 must have empty manageOrder", t1Route.manageOrder.isEmpty())
        val t1Bundle = SessionBundleBuilder.assemble(t1Route, raType = "T1", recordId = "TEST_T1")
        assertEquals("0", t1Bundle.getAsJsonObject("finish_payload").get("recodeDislikes").asString)
        assertEquals(0, t1Bundle.getAsJsonObject("finish_payload").getAsJsonArray("manageList").size())

        // 2) Stress test across rules, lanes, pauses, fast/slow paces, and strictNoGrass
        val configs = listOf(
            RunParams(distanceM = 2000.0, paceMinKm = 6.2, raType = "T3", selectCheckpoints = 5, laneMode = LaneMode.BALANCED, seed = 101),
            RunParams(distanceM = 2400.0, paceMinKm = 5.8, raType = "T4", selectCheckpoints = 6, laneMode = LaneMode.INNER, seed = 202),
            RunParams(distanceM = 2000.0, paceMinKm = 6.2, paceJitter = 0.0, raType = "T3", selectCheckpoints = 5, laneMode = LaneMode.OUTER, pauseProb = 1.0, seed = 404),
            RunParams(distanceM = 5000.0, paceMinKm = 6.4, raType = "T4", selectCheckpoints = 6, strictNoGrass = true, pauseProb = 1.0, seed = 505),
            RunParams(distanceM = 2000.0, paceMinKm = 4.5, cadenceSpm = 175.0, raType = "T3", selectCheckpoints = 5, pauseProb = 0.0, seed = 606),
            RunParams(distanceM = 2000.0, paceMinKm = 8.0, cadenceSpm = 140.0, raType = "T3", selectCheckpoints = 5, laneMode = LaneMode.WIDE, seed = 707),
        )

        var exportedSample = false
        for (params in configs) {
            val route = StadiumRouteEngine.generate(params, startEpochS = baseEpoch)
            val d = route.diagnostics
            assertTrue("Seed ${params.seed} tier1 failed: $d", d.tier1Passed)
            assertTrue("Seed ${params.seed} tier2 failed: $d", d.tier2Passed)
            assertTrue("Seed ${params.seed} wall causality failed: wall=${d.wallSpanS}, dur=${route.durationS}, pause=${route.pauseSeconds}", d.wallCausalityOk)
            assertTrue("Seed ${params.seed} must be CCW", d.ccwOk)
            assertTrue("Seed ${params.seed} speedStd >= 0.05, got ${d.speedStd}", d.speedStd >= 0.05)
            assertEquals("Seed ${params.seed} deep infield hits", 0, d.deepInfieldHits)
            if (params.strictNoGrass) {
                assertEquals("Seed ${params.seed} strictNoGrass infield hits", 0, d.infieldHits)
            }
            assertTrue("Seed ${params.seed} checkpoints hit all", d.checkpointsHitAll)
            assertTrue("Seed ${params.seed} checkpoint order ok", d.orderOk)
            assertTrue("Seed ${params.seed} maxSpeed=${d.maxSpeedMps}", d.maxSpeedMps <= 6.5)
            assertTrue("Seed ${params.seed} insideFence=${d.insideFenceRatio}", d.insideFenceRatio >= 0.94)

            if (params.laneMode == LaneMode.OUTER) {
                assertTrue(
                    "OUTER pace ${route.pace} should stay close to requested ${params.paceMinKm}",
                    kotlin.math.abs(route.pace - params.paceMinKm) <= 0.65,
                )
            }

            val bundle = SessionBundleBuilder.assemble(
                route = route,
                raType = params.raType,
                deviceName = StadiumRouteEngine.DEFAULT_MODEL,
                recordId = "TEST_${params.seed}",
            )
            val firstBatch = bundle.getAsJsonArray("batches").get(0).asJsonObject
            val cardPts = firstBatch.getAsJsonArray("cardPointList")
            var sawNativePrecision = false
            for (pi in 0 until cardPts.size()) {
                val pt = cardPts.get(pi).asJsonObject
                val m = pt.get("runMileage").asDouble
                assertEquals("runMileage must round-trip float32 exactly in JSON", m.toFloat().toDouble(), m, 0.0)
                val lngStr = pt.get("point").asString.substringBefore(',')
                if (lngStr.substringAfter('.', "").length > 8) sawNativePrecision = true
            }
            assertTrue("point coordinates must keep native Double.toString() >8 decimals", sawNativePrecision)

            val manageList = bundle.getAsJsonObject("finish_payload").getAsJsonArray("manageList")
            for (i in 0 until manageList.size()) {
                val item = manageList.get(i).asJsonObject
                val origIdx = item.get("index").asInt
                val expectedCp = StadiumRouteEngine.HFUT_CHECKPOINTS[origIdx]
                val expectedPoint = String.format(Locale.US, "%.6f,%.6f", expectedCp.lon, expectedCp.lat)
                assertEquals(expectedPoint, item.get("point").asString)
            }

            if (!exportedSample && params.raType == "T3") {
                val outFile = File("build/test-results/kotlin_sample_bundle.json")
                outFile.parentFile?.mkdirs()
                outFile.writeText(SessionBundleBuilder.gson.toJson(bundle), Charsets.UTF_8)
                exportedSample = true
            }
        }
        assertTrue(exportedSample)

        // 3) Export 16 representative bundles mirroring validator.py:815-835 for Python Tier 1-4 audit
        val evalArr = JsonArray()
        val realPaces = doubleArrayOf(8.41, 6.89, 6.81, 5.57, 5.60, 7.02, 5.79, 6.55, 6.10, 6.11, 6.10, 5.65, 5.83)
        val evalRng = kotlin.random.Random(20261126L)
        for (i in 0 until 16) {
            val pace = realPaces[i % realPaces.size] * (0.97 + evalRng.nextDouble() * 0.06)
            val r = StadiumRouteEngine.generate(
                RunParams(
                    distanceM = 2000.0,
                    paceMinKm = pace,
                    cadenceSpm = 150.0,
                    paceJitter = 0.0,
                    cadenceJitter = 0.06,
                    raType = "T3",
                    selectCheckpoints = 5,
                    pauseProb = 0.42,
                    seed = 20261126 + i * 7919,
                ),
                startEpochS = baseEpoch + i * 86400L,
            )
            evalArr.add(
                SessionBundleBuilder.assemble(
                    route = r,
                    raType = "T3",
                    deviceName = StadiumRouteEngine.DEFAULT_MODEL,
                    recordId = "EVAL_$i",
                ),
            )
        }
        val evalFile = File("build/test-results/kotlin_eval_bundles.json")
        evalFile.parentFile?.mkdirs()
        evalFile.writeText(SessionBundleBuilder.gson.toJson(evalArr), Charsets.UTF_8)
    }

    @Test
    fun perRunPaceAndCadenceJitterProducesNaturalVariation() {
        val baseEpoch = SessionBundleBuilder.parseEpochCn("2026-12-26 10:00:00")
        val seeds = intArrayOf(1101, 2207, 3313, 4421, 5531, 6637, 7741, 8863)
        val routes = seeds.map { s ->
            val r = StadiumRouteEngine.generate(
                RunParams(
                    distanceM = 2000.0,
                    paceMinKm = 6.2,
                    cadenceSpm = 150.0,
                    paceJitter = 0.08,
                    cadenceJitter = 0.06,
                    pauseProb = 0.0,
                    seed = s,
                ),
                startEpochS = baseEpoch,
            )
            assertTrue("Seed $s tier1 failed: ${r.diagnostics}", r.diagnostics.tier1Passed)
            assertTrue("Seed $s tier2 failed: ${r.diagnostics}", r.diagnostics.tier2Passed)
            assertTrue("Seed $s pace ${r.pace} out of [4.5, 8.5]", r.pace in 4.5..8.5)
            r
        }

        // Same seed must be 100% deterministic (preview == upload WYSIWYG parity)
        val replay = StadiumRouteEngine.generate(
            RunParams(
                distanceM = 2000.0,
                paceMinKm = 6.2,
                cadenceSpm = 150.0,
                paceJitter = 0.08,
                cadenceJitter = 0.06,
                pauseProb = 0.0,
                seed = seeds[0],
            ),
            startEpochS = baseEpoch,
        )
        assertEquals(routes[0].durationS, replay.durationS)
        assertEquals(routes[0].pace, replay.pace, 0.0)
        assertEquals(routes[0].cadence, replay.cadence, 0.0)
        assertEquals(routes[0].totalSteps, replay.totalSteps)

        val durSpan = routes.maxOf { it.durationS } - routes.minOf { it.durationS }
        val paceSpan = routes.maxOf { it.pace } - routes.minOf { it.pace }
        val cadSpan = routes.maxOf { it.cadence } - routes.minOf { it.cadence }
        assertTrue("Expected durationS spread >= 40s, got $durSpan", durSpan >= 40)
        assertTrue("Expected pace spread >= 0.30, got $paceSpan", paceSpan >= 0.30)
        assertTrue("Expected cadence spread >= 4.0, got $cadSpan", cadSpan >= 4.0)

        val fixed = StadiumRouteEngine.generate(
            RunParams(
                distanceM = 2000.0,
                paceMinKm = 6.2,
                cadenceSpm = 150.0,
                paceJitter = 0.0,
                cadenceJitter = 0.0,
                pauseProb = 0.0,
                seed = 12345,
            ),
            startEpochS = baseEpoch,
        )
        assertTrue("Zero jitter pace ${fixed.pace} should stay near 6.2", kotlin.math.abs(fixed.pace - 6.2) <= 0.45)

        // Boundary paces with max UI jitter (0.15) must stay finite and satisfy Tier 1/2
        for (edgePace in doubleArrayOf(4.5, 8.5)) {
            val edge = StadiumRouteEngine.generate(
                RunParams(
                    distanceM = 2000.0,
                    paceMinKm = edgePace,
                    cadenceSpm = 150.0,
                    paceJitter = 0.15,
                    cadenceJitter = 0.0,
                    pauseProb = 0.0,
                    seed = 54321,
                ),
                startEpochS = baseEpoch,
            )
            assertTrue("Edge pace $edgePace failed tier1: ${edge.diagnostics}", edge.diagnostics.tier1Passed)
            assertTrue("Edge pace $edgePace failed tier2: ${edge.diagnostics}", edge.diagnostics.tier2Passed)
            assertTrue("Edge pace $edgePace result ${edge.pace} out of [4.1, 9.2]", edge.pace in 4.1..9.2)
        }

        // Legacy SavedRunPrefs JSON without jitter fields must preserve 0.08 / 0.06 defaults
        val legacyJson = """{"distanceM":2500.0,"paceMinKm":6.0,"cadenceSpm":152.0,"raType":"T3","selectCheckpoints":5,"seed":777}"""
        val dto = SessionBundleBuilder.gson.fromJson(legacyJson, com.yunzhi.workbench.storage.SavedRunPrefs::class.java)
        assertEquals(0.08, dto.paceJitter, 0.0)
        assertEquals(0.06, dto.cadenceJitter, 0.0)
        assertEquals(0.42, dto.pauseProb, 0.0)
    }
}
