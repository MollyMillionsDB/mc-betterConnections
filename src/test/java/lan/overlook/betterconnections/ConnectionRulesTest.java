package lan.overlook.betterconnections;

import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;
import static lan.overlook.betterconnections.ConnectionRules.Kind.*;

class ConnectionRulesTest {
    @Test void allPairsAreSymmetricAndOnlyExpectedPairsAllowed() {
        var rules = new ConnectionRules(true, true, true, true);
        for (var a : ConnectionRules.Kind.values()) {
            for (var b : ConnectionRules.Kind.values()) {
                boolean fenceA = a == WOOD_FENCE || a == NETHER_FENCE;
                boolean fenceB = b == WOOD_FENCE || b == NETHER_FENCE;
                boolean expected = (fenceA && fenceB && a != b)
                        || (fenceA && (b == PANE || b == BAR || b == WALL))
                        || (fenceB && (a == PANE || a == BAR || a == WALL));
                assertEquals(expected, rules.allows(a, b), a + " / " + b);
                assertEquals(rules.allows(a, b), rules.allows(b, a));
            }
        }
    }
    @Test void eachOptionIsIndependent() {
        assertFalse(new ConnectionRules(false,true,true,true).allows(WOOD_FENCE,PANE));
        assertTrue(new ConnectionRules(false,true,true,true).allows(WOOD_FENCE,WALL));
        assertFalse(new ConnectionRules(true,false,true,true).allows(NETHER_FENCE,WALL));
        assertTrue(new ConnectionRules(true,false,true,true).allows(NETHER_FENCE,BAR));
        assertFalse(new ConnectionRules(true,true,false,true).allows(WOOD_FENCE,BAR));
        assertFalse(new ConnectionRules(true,true,true,false).allows(WOOD_FENCE,NETHER_FENCE));
        var none = new ConnectionRules(false,false,false,false);
        for (var a : ConnectionRules.Kind.values())
            for (var b : ConnectionRules.Kind.values()) assertFalse(none.allows(a,b));
    }
}
