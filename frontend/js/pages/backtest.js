import { api } from "../api.js";
import { drawEquityLine, fmtNum } from "../chart.js";

export const BacktestPanel = {
  name: "BacktestPanel",
  props: { symbolId: Number, strategyId: Number },
  emits: ["toast"],
  data() {
    return {
      batches: [],
      equity: [],
      capital: 1000000,
      loading: false,
      selectedBatch: null,
      voidDetail: null,
      verify: null,
    };
  },
  async mounted() {
    await this.reload();
  },
  template: `
  <section>
    <h2>回测批</h2>
    <div class="sim-bar">
      <label>起始资金<input class="num" type="number" v-model.number="capital" /></label>
      <button :disabled="loading || !symbolId || !strategyId" @click="run">运行回测批</button>
      <span v-if="!symbolId || !strategyId">请先在研究台选择品种与策略</span>
    </div>
    <table class="data-table" style="margin-top:0.75rem">
      <thead>
        <tr><th>批次号</th><th>策略</th><th>品种</th><th>起始</th><th>结束</th><th>状态</th><th>胜率</th><th>回撤</th><th></th><th></th></tr>
      </thead>
      <tbody>
        <tr v-for="b in batches" :key="b.id" :class="{ 'row-void': b.状态==='作废' }">
          <td class="num">{{ b.批次号 }}</td>
          <td>{{ b.策略名 }}</td>
          <td>{{ b.品种代码 }}</td>
          <td class="num">{{ fmt(b.起始资金) }}</td>
          <td class="num">{{ fmt(b.结束资金) }}</td>
          <td :class="{ 'tag-void': b.状态==='作废' }">{{ b.状态 }}</td>
          <td class="num">{{ pct(b.胜率) }}</td>
          <td class="num">{{ pct(b.最大回撤) }}</td>
          <td><button @click="loadCurve(b.id)">曲线</button></td>
          <td>
            <button v-if="b.状态!=='作废'" @click="voidIt(b.id)">作废</button>
            <button v-else @click="inspectVoid(b.id)">作废详情/互证</button>
          </td>
        </tr>
      </tbody>
    </table>
    <div class="chart-box" ref="eqBox" style="min-height:220px;margin-top:0.75rem"></div>

    <div v-if="voidDetail" class="void-card" style="margin-top:0.9rem">
      <h3>作废详情 · {{ voidDetail.batch.批次号 }} <span class="tag-void">真作废</span></h3>
      <table class="data-table">
        <tbody>
          <tr><th>批状态</th><td>{{ voidDetail.batch.状态 }}</td></tr>
          <tr><th>活轨权益点（现行曲线）</th><td class="num">{{ voidDetail.live_points }}</td></tr>
          <tr v-if="voidDetail.true_void">
            <th>作废真值点数（归档轨）</th><td class="num">{{ voidDetail.true_void.true_points }}</td>
          </tr>
          <tr v-if="voidDetail.true_void">
            <th>作废真值终值（不加点多）</th><td class="num">{{ fmt(voidDetail.true_void.final_equity) }}</td>
          </tr>
          <tr v-if="voidDetail.true_void">
            <th>隔离虚点（加点影）</th><td class="num">{{ voidDetail.true_void.quarantined_shadow_points }}</td>
          </tr>
          <tr v-if="voidDetail.true_void">
            <th>作废票号</th><td class="num">{{ voidDetail.true_void.ticket }}</td>
          </tr>
        </tbody>
      </table>

      <h3 style="margin-top:0.75rem">校验互证卡片</h3>
      <table v-if="verify" class="data-table">
        <tbody>
          <tr><th>真作废集在册</th><td>{{ verify.voided ? '是' : '否' }}</td></tr>
          <tr>
            <th>互证结论</th>
            <td :class="verify.all_green ? 'verify-green' : 'verify-red'">
              {{ verify.all_green ? '齐绿（一致）' : '标红：作废批活轨仍有加点影' }}
            </td>
          </tr>
          <tr><th>活轨加点影数</th><td class="num">{{ verify.shadow_live_points }}</td></tr>
          <tr><th>归档真值点数</th><td class="num">{{ verify.archived_points }}</td></tr>
          <tr><th>是否加点多（虚胖）</th><td>{{ verify.points_inflated ? '是' : '否' }}</td></tr>
        </tbody>
      </table>
    </div>
  </section>
  `,
  methods: {
    fmt: fmtNum,
    pct(v) {
      if (v === null || v === undefined) return "—";
      return (Number(v) * 100).toFixed(2) + "%";
    },
    async reload() {
      const data = await api.backtestBatches();
      this.batches = data.items || [];
    },
    async run() {
      this.loading = true;
      try {
        const res = await api.runBacktest({
          strategy_id: this.strategyId,
          symbol_id: this.symbolId,
          capital: this.capital,
        });
        this.$emit("toast", `批次 ${res.batch_code} 完成，终值 ${fmtNum(res.end_capital)}`);
        await this.reload();
        await this.loadCurve(res.batch_id);
      } catch (e) {
        this.$emit("toast", e.message);
      } finally {
        this.loading = false;
      }
    },
    async loadCurve(id) {
      this.selectedBatch = id;
      this.voidDetail = null;
      this.verify = null;
      const data = await api.batchEquity(id);
      this.equity = data.points || [];
      drawEquityLine(this.$refs.eqBox, this.equity, 720, 220);
    },
    async voidIt(id) {
      try {
        await api.voidBatch(id, "前端作废：禁止回灌权益");
        this.$emit("toast", `批次 #${id} 已作废，真值沉归档，活轨清零`);
        await this.reload();
        await this.loadCurve(id);
        await this.inspectVoid(id);
      } catch (e) {
        this.$emit("toast", e.message);
      }
    },
    async inspectVoid(id) {
      await this.loadCurve(id);
      this.voidDetail = await api.voidDetail(id);
      this.verify = await api.voidCrossVerify(id);
    },
  },
};
