package com.bennybar.runnersidekick

import com.bennybar.runnersidekick.data.remote.ActivityDetail
import com.bennybar.runnersidekick.data.remote.Endurance
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * The server's actual responses (generated from the backend on synthetic history: a steady 8-week history, then a
 * 45- and a 59-minute run with a fatigue report), not hand-written samples: every field the server really sends must
 * decode, with its real number types.
 */
class RealServerResponsesTest {
    private val json = Json { ignoreUnknownKeys = true; explicitNulls = false }  // as ApiClient

    private fun read(name: String) = checkNotNull(javaClass.classLoader?.getResource(name)) { name }.readText()

    @Test fun runDetailWithSessionDurabilityDecodes() {
        val d = json.decodeFromString<ActivityDetail>(read("run_detail.json"))
        val sd = assertNotNull(d.report?.sessionDurability).let { d.report!!.sessionDurability!! }
        assertEquals("good", sd.suitability)
        assertTrue(sd.aerobic?.windows?.isNotEmpty() == true)
        assertTrue(sd.duration?.milestones?.any { it.id == "first_10k" } == true)
        assertEquals(8.5, sd.athlete?.fatigueOnsetKm)
    }

    @Test fun enduranceDecodes() {
        val e = json.decodeFromString<Endurance>(read("endurance.json"))
        assertEquals(4, e.components.size)
        assertNotNull(e.trend)
        assertNotNull(e.index)
    }

    @Test fun scoresDecode() {
        val o = json.parseToJsonElement(read("scores.json")).jsonObject
        val run = json.decodeFromJsonElement(com.bennybar.runnersidekick.data.remote.DurabilityScore.serializer(), o.getValue("run"))
        assertEquals(78.0, run.value)
        assertEquals(4, run.parts.size)
        assertTrue(run.summary!!.startsWith("Held up well"))
        val ix = json.decodeFromJsonElement(com.bennybar.runnersidekick.data.remote.EnduranceIndex.serializer(), o.getValue("index"))
        assertTrue(ix.provisional)
        assertEquals(65.0, ix.value)
        assertTrue(ix.summary!!.startsWith("Above your baseline"))
    }
}
