package lan.overlook.betterconnections;

/** Only additional connections; native connections are left to Minecraft. */
record ConnectionRules(boolean panes, boolean walls, boolean bars, boolean mixedFences) {
    enum Kind { WOOD_FENCE, NETHER_FENCE, PANE, BAR, WALL, OTHER }

    private static boolean fence(Kind kind) {
        return kind == Kind.WOOD_FENCE || kind == Kind.NETHER_FENCE;
    }

    boolean allows(Kind a, Kind b) {
        if (fence(a) && fence(b)) return a != b && mixedFences;
        if (!fence(a) && !fence(b)) return false;
        Kind other = fence(a) ? b : a;
        return switch (other) {
            case PANE -> panes;
            case WALL -> walls;
            case BAR -> bars;
            default -> false;
        };
    }
}
