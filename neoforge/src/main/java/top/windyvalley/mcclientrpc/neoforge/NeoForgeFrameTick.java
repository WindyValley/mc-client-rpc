package top.windyvalley.mcclientrpc.neoforge;

import net.neoforged.api.distmarker.Dist;
import net.neoforged.bus.api.SubscribeEvent;
import net.neoforged.fml.common.EventBusSubscriber;
import net.neoforged.neoforge.client.event.RenderFrameEvent;
import top.windyvalley.mcclientrpc.ClientRpcService;
import top.windyvalley.mcclientrpc.McClientRpc;

/**
 * 用 NeoForge 的 {@link RenderFrameEvent} 驱动 RPC 任务队列（render thread，每帧一次）。
 *
 * <p><b>为什么不用 Architectury 的 {@code ClientTickEvent.CLIENT_POST}：</b>
 * 实测在 26.3 上该事件一次都没派发到本 mod（tick 探针日志从未出现），
 * 而 {@code runTick} 的前置条件是
 * {@code ticksToDo > 0 && isLevelRunningNormally()}：
 * 渲染被节流/停摆时 {@code ticksToDo} 为 0，{@code Minecraft.tick()} 不执行，
 * CLIENT_POST 自然永不触发，任务队列就永不消费。
 *
 * <p>{@code RenderFrameEvent.Post} 由渲染循环每帧无条件派发（只要在出帧），
 * 比 tick 更可靠且频率更高（帧率 > 20 tps），任务响应延迟更小。
 */
@EventBusSubscriber(modid = McClientRpc.MOD_ID, value = Dist.CLIENT)
public final class NeoForgeFrameTick {

    private NeoForgeFrameTick() {
    }

    /** 帧计数（诊断用）：证明 RenderFrameEvent 在持续派发。 */
    private static int FRAME_COUNT;

    @SubscribeEvent
    public static void onRenderFrame(RenderFrameEvent.Post event) {
        ClientRpcService svc = McClientRpc.rpc();
        if (svc != null) {
            // 帧计数探针：证明 RenderFrameEvent 在「持续」派发，不只是加载屏首帧一次。
            FRAME_COUNT++;
            if (FRAME_COUNT == 1 || FRAME_COUNT == 100 || FRAME_COUNT % 600 == 0) {
                McClientRpc.LOGGER.info("[RPC] RenderFrameEvent 派发计数={}", FRAME_COUNT);
            }
            svc.tick();
        }
    }
}
