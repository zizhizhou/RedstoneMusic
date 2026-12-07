import java.lang.instrument.Instrumentation;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Locale;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ConcurrentLinkedQueue;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;
import net.minecraft.client.Minecraft;

/** Operate only the disposable local RsmTake world. Audio comes from OpenAL. */
public class Recorder {
    private record Event(long nanos, long tick, String sound, double x, double y, double z,
                         float pitch, float volume) {}
    public static void premain(String args, Instrumentation instrumentation) {
        Thread worker = new Thread(() -> {
            try {
                record(instrumentation);
            } catch (Throwable error) {
                error.printStackTrace();
                try { Files.writeString(Path.of("capture-error.txt"), error.toString()); }
                catch (Exception ignored) {}
            } finally {
                Minecraft mc = Minecraft.getInstance();
                if (mc != null) mc.execute(mc::stop);
            }
        }, "Redstone Music recorder");
        worker.setDaemon(true);
        worker.start();
    }

    private static void record(Instrumentation instrumentation) throws Exception {
        long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(150);
        boolean requested = false;
        Minecraft mc;
        while (true) {
            boolean loaded = false;
            for (Class<?> c : instrumentation.getAllLoadedClasses()) {
                if (c.getName().equals("net.minecraft.client.Minecraft")) { loaded = true; break; }
            }
            mc = loaded ? Minecraft.getInstance() : null;
            if (mc != null && mc.gui != null && mc.gameRenderer != null) {
                var screen = mc.gui.screen();
                if (mc.level != null && mc.player != null && mc.getSingleplayerServer() != null && screen == null) break;
                if (!requested && screen != null && screen.getClass().getSimpleName().equals("TitleScreen")) {
                    requested = true;
                    final var client = mc;
                    client.execute(() -> client.createWorldOpenFlows().openWorld("RsmTake", () -> {}));
                }
            }
            if (System.nanoTime() > deadline) throw new IllegalStateException("Timed out opening RsmTake");
            Thread.sleep(100);
        }
        final var client = mc;
        final var server = client.getSingleplayerServer();
        int tps = Integer.getInteger("rsm.tps");
        var notes = new AtomicInteger();
        var heardStart = new AtomicBoolean();
        var heardEnd = new AtomicBoolean();
        var events = new ConcurrentLinkedQueue<Event>();
        var ready = new CompletableFuture<Void>();
        client.execute(() -> {
            client.getSoundManager().addListener((sound, definition, range) -> {
                String id = sound.getIdentifier().toString();
                if (id.startsWith("minecraft:block.note_block.")) {
                    notes.incrementAndGet();
                    events.add(new Event(System.nanoTime(), server.overworld().getGameTime(), id,
                        sound.getX(), sound.getY(), sound.getZ(), sound.getPitch(), sound.getVolume()));
                }
                if (id.equals("rsm:sync_start")) heardStart.set(true);
                if (id.equals("rsm:sync_end")) heardEnd.set(true);
            });
            ready.complete(null);
        });
        ready.get(10, TimeUnit.SECONDS);
        Thread.sleep(1500);
        server.execute(() -> {
            server.getCommands().performPrefixedCommand(server.createCommandSourceStack(), "tick rate " + tps);
            server.getCommands().performPrefixedCommand(server.createCommandSourceStack(), "function rsm:start");
        });
        deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(Integer.getInteger("rsm.seconds") + 180L);
        while (!heardEnd.get()) {
            if (System.nanoTime() > deadline) throw new IllegalStateException("Missing end slate");
            client.execute(() -> client.getFramerateLimitTracker().onInputReceived());
            Thread.sleep(250);
        }
        Thread.sleep(1100);
        try (var csv = Files.newBufferedWriter(Path.of("events.csv"))) {
            csv.write("nanos,tick,sound,x,y,z,pitch,volume\n");
            for (var e : events) {
                csv.write(String.format(Locale.ROOT, "%d,%d,%s,%.4f,%.4f,%.4f,%.8f,%.8f%n",
                    e.nanos, e.tick, e.sound, e.x, e.y, e.z, e.pitch, e.volume));
            }
        }
        int expected = 2 * Integer.getInteger("rsm.notes");
        if (!heardStart.get() || notes.get() != expected) {
            throw new IllegalStateException("Expected two slates and " + expected + " note callbacks; heard " + notes.get() + " callbacks");
        }
        Files.writeString(Path.of("capture-ok.txt"), Integer.toString(notes.get()));
    }
}
