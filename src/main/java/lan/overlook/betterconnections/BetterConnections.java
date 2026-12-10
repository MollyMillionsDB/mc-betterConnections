package lan.overlook.betterconnections;

import org.bukkit.Bukkit;
import org.bukkit.Material;
import org.bukkit.World;
import org.bukkit.block.Block;
import org.bukkit.block.BlockFace;
import org.bukkit.block.data.BlockData;
import org.bukkit.block.data.MultipleFacing;
import org.bukkit.block.data.type.Wall;
import org.bukkit.command.Command;
import org.bukkit.command.CommandSender;
import org.bukkit.configuration.InvalidConfigurationException;
import org.bukkit.configuration.file.YamlConfiguration;
import org.bukkit.event.EventHandler;
import org.bukkit.event.EventPriority;
import org.bukkit.event.Listener;
import org.bukkit.event.block.*;
import org.bukkit.event.entity.EntityExplodeEvent;
import org.bukkit.plugin.java.JavaPlugin;

import java.io.File;
import java.io.IOException;
import java.util.ArrayDeque;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.UUID;

import lan.overlook.betterconnections.ConnectionRules.Kind;

public final class BetterConnections extends JavaPlugin implements Listener {
    private static final BlockFace[] HORIZONTAL = {
            BlockFace.NORTH, BlockFace.EAST, BlockFace.SOUTH, BlockFace.WEST
    };
    private static final BlockFace[] NEIGHBORS = {
            BlockFace.NORTH, BlockFace.EAST, BlockFace.SOUTH, BlockFace.WEST,
            BlockFace.UP, BlockFace.DOWN
    };
    private static final int MAX_PENDING = 32768;
    private final ArrayDeque<Position> queue = new ArrayDeque<>();
    private final Set<Position> queued = new HashSet<>();
    private Set<String> worlds;
    private ConnectionRules rules;
    private int budget;
    private boolean applying;

    @Override public void onEnable() {
        saveDefaultConfig();
        try {
            loadSettings();
        } catch (IOException | InvalidConfigurationException | IllegalArgumentException e) {
            getLogger().severe("Invalid configuration: " + e.getMessage());
            getServer().getPluginManager().disablePlugin(this);
            return;
        }
        getServer().getPluginManager().registerEvents(this, this);
        getServer().getScheduler().runTaskTimer(this, this::drain, 1L, 1L);
        getLogger().info("Enabled for worlds: " + worlds);
    }

    private void loadSettings() throws IOException, InvalidConfigurationException {
        var config = new YamlConfiguration();
        config.load(new File(getDataFolder(), "config.yml"));
        List<?> rawWorlds = config.getList("worlds");
        if (rawWorlds == null || rawWorlds.stream().anyMatch(x -> !(x instanceof String s) || s.isBlank())) {
            throw new IllegalArgumentException("worlds must be a list of non-empty world names");
        }
        Set<String> newWorlds = Set.copyOf(config.getStringList("worlds"));
        var newRules = new ConnectionRules(
                readBoolean(config, "connections.fences-to-panes"),
                readBoolean(config, "connections.fences-to-walls"),
                readBoolean(config, "connections.fences-to-bars"),
                readBoolean(config, "connections.wood-to-nether-fences"));
        int newBudget = config.getInt("max-blocks-per-tick", 512);
        if ((config.contains("max-blocks-per-tick") && !config.isInt("max-blocks-per-tick"))
                || newBudget < 1 || newBudget > 4096) {
            throw new IllegalArgumentException("max-blocks-per-tick must be an integer from 1 to 4096");
        }
        // Only publish a new configuration after all fields have been validated.
        worlds = newWorlds;
        rules = newRules;
        budget = newBudget;
        queue.clear();
        queued.clear();
    }

    private static boolean readBoolean(YamlConfiguration config, String path) {
        if (config.contains(path) && !config.isBoolean(path)) {
            throw new IllegalArgumentException(path + " must be true or false");
        }
        return config.getBoolean(path, true);
    }

    @Override public boolean onCommand(CommandSender sender, Command command, String label, String[] args) {
        if (!sender.hasPermission("betterconnections.admin")) {
            sender.sendMessage("You do not have permission to manage BetterConnections.");
            return true;
        }
        if (args.length != 1) return false;
        if (args[0].equalsIgnoreCase("reload")) {
            try {
                loadSettings();
                sender.sendMessage("BetterConnections configuration reloaded. Worlds: " + worlds);
            } catch (IOException | InvalidConfigurationException | IllegalArgumentException e) {
                sender.sendMessage("Reload rejected; previous settings remain active: " + e.getMessage());
            }
            return true;
        }
        if (args[0].equalsIgnoreCase("status")) {
            sender.sendMessage("BetterConnections " + getPluginMeta().getVersion() + " | Worlds: " + worlds
                    + " | Queue: " + queue.size() + " | Budget: " + budget);
            sender.sendMessage("Rules: " + rules);
            return true;
        }
        return false;
    }

    @Override public void onDisable() {
        queue.clear();
        queued.clear();
    }

    private boolean enabled(World world) {
        return worlds.contains("*") || worlds.contains(world.getName());
    }

    private record Position(UUID world, int x, int y, int z) {
        static Position of(Block b) {
            return new Position(b.getWorld().getUID(), b.getX(), b.getY(), b.getZ());
        }
    }

    private static boolean available(World w, int x, int y, int z) {
        return y >= w.getMinHeight() && y < w.getMaxHeight()
                && w.isChunkLoaded(x >> 4, z >> 4);
    }

    private static Block adjacent(Block b, BlockFace face) {
        int x = b.getX() + face.getModX();
        int y = b.getY() + face.getModY();
        int z = b.getZ() + face.getModZ();
        return available(b.getWorld(), x, y, z) ? b.getWorld().getBlockAt(x, y, z) : null;
    }

    private static Kind kind(Material material) {
        String name = material.name();
        if (material == Material.NETHER_BRICK_FENCE) return Kind.NETHER_FENCE;
        if (name.endsWith("_FENCE")) return Kind.WOOD_FENCE;
        if (name.endsWith("_WALL")) return Kind.WALL;
        if (name.endsWith("GLASS_PANE")) return Kind.PANE;
        if (name.endsWith("_BARS")) return Kind.BAR;
        return Kind.OTHER;
    }

    private void enqueue(Block b) {
        if (b == null || !enabled(b.getWorld()) || queue.size() >= MAX_PENDING) return;
        if (!available(b.getWorld(), b.getX(), b.getY(), b.getZ())) return;
        if (kind(b.getType()) == Kind.OTHER) return;
        Position p = Position.of(b);
        if (queued.add(p)) queue.add(p);
    }

    private void around(Block b) {
        if (applying || !enabled(b.getWorld())) return;
        enqueue(b);
        for (BlockFace face : NEIGHBORS) enqueue(adjacent(b, face));
    }

    @EventHandler(priority = EventPriority.MONITOR, ignoreCancelled = true)
    public void place(BlockPlaceEvent event) {
        around(event.getBlockPlaced());
        if (event instanceof BlockMultiPlaceEvent multi) {
            multi.getReplacedBlockStates().forEach(state -> around(state.getBlock()));
        }
    }

    @EventHandler(priority = EventPriority.MONITOR, ignoreCancelled = true)
    public void breakBlock(BlockBreakEvent event) { around(event.getBlock()); }

    @EventHandler(priority = EventPriority.MONITOR, ignoreCancelled = true)
    public void physics(BlockPhysicsEvent event) {
        if (applying || !enabled(event.getBlock().getWorld())) return;
        // Paper may emit physics only for the root block. Inspect its local
        // neighborhood, then repair on the next tick after vanilla updates.
        around(event.getBlock());
        Block source = event.getSourceBlock();
        if (!source.equals(event.getBlock()) && available(source.getWorld(), source.getX(), source.getY(), source.getZ())
                && kind(source.getType()) != Kind.OTHER) around(source);
    }

    @EventHandler(priority = EventPriority.MONITOR, ignoreCancelled = true)
    public void entityExplosion(EntityExplodeEvent event) {
        event.blockList().forEach(this::around);
    }

    @EventHandler(priority = EventPriority.MONITOR, ignoreCancelled = true)
    public void blockExplosion(BlockExplodeEvent event) {
        event.blockList().forEach(this::around);
    }

    @EventHandler(priority = EventPriority.MONITOR, ignoreCancelled = true)
    public void pistonExtend(BlockPistonExtendEvent event) {
        piston(event.getBlocks(), event.getDirection());
    }

    @EventHandler(priority = EventPriority.MONITOR, ignoreCancelled = true)
    public void pistonRetract(BlockPistonRetractEvent event) {
        piston(event.getBlocks(), event.getDirection());
    }

    private void piston(List<Block> moved, BlockFace direction) {
        for (Block b : moved) {
            around(b);
            // Inspect both possible destinations; retract direction differs from
            // extension. Queue existing connectable neighbors on either side.
            Block next = adjacent(b, direction);
            Block prev = adjacent(b, direction.getOppositeFace());
            if (next != null) around(next);
            if (prev != null) around(prev);
        }
    }

    private void drain() {
        int count = Math.min(budget, queue.size());
        applying = true;
        try {
            for (int i = 0; i < count; i++) {
                Position p = queue.removeFirst();
                queued.remove(p);
                World w = Bukkit.getWorld(p.world());
                if (w == null || !enabled(w) || !available(w, p.x(), p.y(), p.z())) continue;
                repair(w.getBlockAt(p.x(), p.y(), p.z()));
            }
        } finally {
            applying = false;
        }
    }

    private void repair(Block block) {
        BlockData data = block.getBlockData();
        Kind a = kind(data.getMaterial());
        if (a == Kind.OTHER) return;
        boolean changed = false;
        for (BlockFace face : HORIZONTAL) {
            Block neighbor = adjacent(block, face);
            if (neighbor == null) continue;
            Kind b = kind(neighbor.getType());
            if (!rules.allows(a, b)) continue;
            if (data instanceof MultipleFacing facing) {
                if (facing.getAllowedFaces().contains(face) && !facing.hasFace(face)) {
                    facing.setFace(face, true);
                    changed = true;
                }
            } else if (data instanceof Wall wall && wall.getHeight(face) == Wall.Height.NONE) {
                wall.setHeight(face, Wall.Height.LOW);
                changed = true;
            }
        }
        // Never cancel vanilla physics and never mutate block types or
        // unrelated properties (e.g. waterlogging). Avoid feedback loops.
        if (changed) block.setBlockData(data, false);
    }
}
