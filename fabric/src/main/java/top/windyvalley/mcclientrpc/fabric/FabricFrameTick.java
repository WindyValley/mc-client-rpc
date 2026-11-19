package top.windyvalley.mcclientrpc.fabric;

import net.fabricmc.fabric.api.client.rendering.v1.hud.HudElement;
import net.fabricmc.fabric.api.client.rendering.v1.hud.HudElementRegistry;
import net.minecraft.client.DeltaTracker;
import net.minecraft.client.gui.GuiGraphicsExtractor;
import net.minecraft.resources.Identifier;
import top.windyvalley.mcclientrpc.ClientRpcService;
import top.windyvalley.mcclientrpc.McClientRpc;

/**
 * 用 Fabric 的 HUD 渲染回调驱动 RPC 任务队列（每帧一次，render thread）。
 *
 * <p><b>为什么不用 {@code ClientTickEvents.END_CLIENT_TICK}：</b>它和 Architectury 的
 * {@code ClientTickEvent} 一样挂在 {@code Minecraft.tick()} 之后，而 26.3 的 tick 派发链是
 * {@code runTick → ticksToDo = advanceGameTime(...) → for (i < min(10, ticksToDo)) → tick()}。
 * 渲染被节流/停摆时 {@code ticksToDo} 为 0，{@code tick()} 一次都不执行，队列就永不消费
 * （NeoForge 侧实测：队列类 RPC 全部精确按 timeout 秒超时）。
 *
 * <p>HUD 元素在每帧渲染时被调用，只要在出帧就一定跑，与 tick 门控无关。
 * 本元素不绘制任何东西，只用来搭一个每帧回调。
 */
public final class FabricFrameTick {

    private static boolean registered;

    private FabricFrameTick() {
    }

    /** 注册每帧驱动（幂等）。 */
    public static void register() {
        if (registered) {
            return;
        }
        registered = true;
        HudElementRegistry.addLast(
                Identifier.parse(McClientRpc.MOD_ID + ":frame_tick"),
                new HudElement() {
                    @Override
                    public void extractRenderState(GuiGraphicsExtractor graphics, DeltaTracker delta) {
                        // 不绘制任何内容，仅借这个每帧回调驱动任务队列。
                        ClientRpcService svc = McClientRpc.rpc();
                        if (svc != null) {
                            svc.tick();
                        }
                    }
                });
    }
}
