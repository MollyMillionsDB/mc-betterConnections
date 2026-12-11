package lan.overlook.betterconnections;

import java.util.Collection;
import java.util.Set;
import java.util.TreeSet;

/** Plain text for in-game chat, console and narrow RCON terminals. */
final class StatusReport {
    private StatusReport() {}

    static boolean enabled(Set<String> configured, String world) {
        return configured.contains("*") || configured.contains(world);
    }

    static String format(String version, Set<String> configured, Collection<String> loaded,
                         ConnectionRules rules, int pending, int budget) {
        var lines = new StringBuilder("BetterConnections ").append(version)
                .append("\n------------------------------\n")
                .append("WORLDS");
        if (configured.contains("*")) lines.append("\n  All worlds (wildcard)");
        for (String world : new TreeSet<>(loaded)) {
            lines.append("\n  ").append(world).append(": ").append(onOff(enabled(configured, world)));
        }
        for (String world : new TreeSet<>(configured)) {
            if (!world.equals("*") && !loaded.contains(world)) {
                lines.append("\n  ").append(world).append(": ON (not loaded)");
            }
        }
        if (loaded.isEmpty() && configured.isEmpty()) lines.append("\n  None enabled");
        lines.append("\nCONNECTION RULES")
                .append("\n  Fences / panes: ").append(onOff(rules.panes()))
                .append("\n  Fences / walls: ").append(onOff(rules.walls()))
                .append("\n  Fences / bars: ").append(onOff(rules.bars()))
                .append("\n  Mixed fence types: ").append(onOff(rules.mixedFences()))
                .append("\nPERFORMANCE")
                .append("\n  Pending updates: ").append(pending)
                .append("\n  Max per tick: ").append(budget);
        return lines.toString();
    }

    private static String onOff(boolean enabled) {
        return enabled ? "ON" : "OFF";
    }
}
