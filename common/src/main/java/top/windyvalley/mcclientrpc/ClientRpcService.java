package top.windyvalley.mcclientrpc;

import net.minecraft.client.Minecraft;
import top.windyvalley.mcclientrpc.client.ClientPlayerController;
import top.windyvalley.mcclientrpc.protocol.RpcDispatcher;
import top.windyvalley.mcclientrpc.protocol.RpcServer;

/**
 * 客户端 RPC 服务 —— 组装协议层、网络层与玩家操控器。
 *
 * <p>生命周期随客户端（非服务端）。tick 由平台层 ClientTickEvent 驱动，
 * 每帧调用 {@link #tick()} 让排队的操控任务在 render thread 执行。
 */
public final class ClientRpcService {

    private final ClientPlayerController controller = new ClientPlayerController();
    private final RpcDispatcher dispatcher = new RpcDispatcher();
    private RpcServer server;

    /** tick 探针是否已打过日志（只打一次，避免刷屏）。 */
    private volatile boolean tickProbeLogged;

    /**
     * 延迟取 Minecraft 实例 —— **不能在字段初始化时取**。
     *
     * <p>本对象在 mod 构造期（{@code modloading-worker} 线程）创建，
     * 那时 {@code Minecraft.getInstance()} 还是 null；写成
     * {@code private final Minecraft mc = Minecraft.getInstance()} 会锁死 null，
     * 之后所有 {@code mc.xxx} 都抛 NPE。
     */
    private static Minecraft mc() {
        return Minecraft.getInstance();
    }

    /** 启动 RPC 服务并注册全部操控方法。 */
    public void start() {
        controller.registerHandlers(dispatcher);
        server = new RpcServer(dispatcher, ClientPlayerController.DEFAULT_PORT);
        server.start();
        McClientRpc.LOGGER.info("[RPC] 服务已启动，监听 127.0.0.1:{}",
                ClientPlayerController.DEFAULT_PORT);
    }

    /**
     * 客户端每帧驱动（render thread）：执行排队的操控任务。
     *
     * <p>调用方是平台层的帧事件（NeoForge 用 {@code RenderFrameEvent.Post}）。
     * 为什么不用 {@code ClientTickEvent.CLIENT_POST}：26.3 的 tick 派发链是
     * {@code runTick → ticksToDo = advanceGameTime(...) → for (i < min(10, ticksToDo))
     * → Minecraft.tick() → 派发 CLIENT_POST}。渲染被节流/停摆时 {@code ticksToDo} 为 0，
     * {@code tick()} 一次都不执行，CLIENT_POST 自然永不触发，队列永不消费。
     * 而帧事件由渲染循环每帧无条件派发，只要在出帧就一定跑。
     */
    public void tick() {
        if (!tickProbeLogged) {
            tickProbeLogged = true;
            McClientRpc.LOGGER.info("[RPC] 帧驱动已接通，任务队列开始被消费");
        }
        controller.tick();
    }

    /** 停止服务。 */
    public void stop() {
        if (server != null) {
            server.stop();
        }
    }

    /** 玩家操控器（供测试/平台层访问）。 */
    public ClientPlayerController controller() {
        return controller;
    }
}
