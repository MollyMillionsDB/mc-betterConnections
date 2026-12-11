package lan.overlook.betterconnections;

import org.junit.jupiter.api.Test;
import java.util.List;
import java.util.Set;

import static org.junit.jupiter.api.Assertions.*;

class StatusReportTest {
    @Test void worldScopeIsOptInAndExact() {
        assertFalse(StatusReport.enabled(Set.of(), "survival"));
        assertTrue(StatusReport.enabled(Set.of("lab"), "lab"));
        assertFalse(StatusReport.enabled(Set.of("lab"), "survival"));
        assertTrue(StatusReport.enabled(Set.of("lab", "survival"), "survival"));
        assertFalse(StatusReport.enabled(Set.of("lab", "survival"), "survival_nether"));
        assertTrue(StatusReport.enabled(Set.of("*"), "survival_nether"));
    }

    @Test void statusMakesWorldScopeAndRulesExplicit() {
        String report = StatusReport.format("0.1.2", Set.of("lab", "offline"),
                List.of("survival", "lab"), new ConnectionRules(true, false, true, false), 3, 512);
        assertEquals("""
                BetterConnections 0.1.2
                ------------------------------
                WORLDS
                  lab: ON
                  survival: OFF
                  offline: ON (not loaded)
                CONNECTION RULES
                  Fences / panes: ON
                  Fences / walls: OFF
                  Fences / bars: ON
                  Mixed fence types: OFF
                PERFORMANCE
                  Pending updates: 3
                  Max per tick: 512""", report);
    }

    @Test void wildcardIsVisible() {
        String report = StatusReport.format("0.1.2", Set.of("*"), List.of("survival"),
                new ConnectionRules(true, true, true, true), 0, 512);
        assertTrue(report.contains("All worlds (wildcard)"));
        assertTrue(report.contains("survival: ON"));
    }
}
