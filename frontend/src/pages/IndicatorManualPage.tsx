type IndicatorManual = {
  id: string;
  title: string;
  subtitle: string;
  status: "已接入" | "即将接入";
  essence: string;
  formulas: string[];
  why: string;
  howToRead: string[];
  caution: string;
  systemUsage: string;
  illustration: "macd" | "kdj" | "psy" | "boll" | "bbiboll";
};

const indicatorManuals: IndicatorManual[] = [
  {
    id: "macd",
    title: "MACD 指标",
    subtitle: "趋势动能：看短期趋势是否正在强过长期趋势",
    status: "已接入",
    essence:
      "MACD 的本质是两条指数均线之间的速度差。DIFF 看短期均线和长期均线的距离，DEA 是 DIFF 的平滑线，红绿柱则把两者的差值可视化。",
    formulas: ["DIFF = EMA(收盘价, 12) − EMA(收盘价, 26)", "DEA = EMA(DIFF, 9)", "MACD 柱 = 2 × (DIFF − DEA)"],
    why:
      "价格上涨本身不等于趋势变强，真正值得关注的是短期价格重心是否持续快于长期价格重心。MACD 把这种“趋势加速度”压缩成 DIFF、DEA 和柱体，方便观察趋势从弱到强、从强转弱的过程。",
    howToRead: [
      "DIFF 上穿 DEA 是金叉，说明短期动能开始强于平滑后的趋势基准。",
      "DIFF 下穿 DEA 是死叉，说明短期动能转弱。",
      "零轴上方更偏多头环境，零轴下方更偏空头环境。",
      "价格创新低但 MACD 低点抬高，可能出现底背离；价格创新高但 MACD 高点降低，可能出现顶背离。",
    ],
    caution:
      "MACD 更适合看趋势和动能变化，在横盘震荡里容易频繁金叉死叉。不要只因为金叉就买，也要结合价格结构、成交量和大盘环境。",
    systemUsage:
      "当前系统已支持 MACD 多周期计算、金叉死叉、零轴位置、背离筛选和详情页副图标记。",
    illustration: "macd",
  },
  {
    id: "kdj",
    title: "KDJ 指标",
    subtitle: "短期摆动：看价格在最近区间里偏强还是偏弱",
    status: "已接入",
    essence:
      "KDJ 的本质是把当前收盘价放回最近一段高低价区间里观察：越靠近区间高位，短期越热；越靠近区间低位，短期越冷。J 线比 K、D 更敏感，容易提前放大短线情绪。",
    formulas: ["RSV = (收盘价 − 9期最低价) ÷ (9期最高价 − 9期最低价) × 100", "K = 前一 K × 2/3 + RSV × 1/3", "D = 前一 D × 2/3 + K × 1/3；J = 3K − 2D"],
    why:
      "很多短线波动不是趋势改变，而是价格在近期区间里的情绪摆动。KDJ 用区间位置衡量这种摆动，所以它能帮助我们识别短期过热、过冷和反弹尝试。",
    howToRead: [
      "K 线上穿 D 线是金叉，说明短线从弱转强。",
      "K 线下穿 D 线是死叉，说明短线从强转弱。",
      "J>100 表示短期偏热，J<0 表示短期偏冷。",
      "20 附近偏超卖，80 附近偏超买，但超买不等于马上跌，超卖也不等于马上涨。",
    ],
    caution:
      "KDJ 很灵敏，优点是反应快，缺点也是反应太快。强趋势中，KDJ 可以长时间处在高位或低位，单独使用容易过早判断反转。",
    systemUsage:
      "当前系统已支持 KDJ 多周期计算、金叉死叉、J 值冷热标签，并在详情页作为 MACD 之后的辅助确认指标。",
    illustration: "kdj",
  },
  {
    id: "psy",
    title: "PSY 指标",
    subtitle: "情绪温度：看最近上涨天数占比是否过热或过冷",
    status: "已接入",
    essence:
      "PSY 的本质是最近一段时间里“上涨这件事”出现得有多密集。它只统计上涨根数占比，不关心每一天涨了多少，所以更像市场情绪温度计，而不是趋势强度指标。",
    formulas: ["PSY = 最近 12 根上涨根数 ÷ 12 × 100", "上涨根 = 当前收盘价 > 前一根收盘价", "PSY ≥ 75 代表上涨天数偏密集；PSY ≤ 25 代表下跌天数偏密集"],
    why:
      "连续上涨会让短线情绪升温，连续下跌会让短线情绪降温。PSY 把这种涨跌频率压缩成 0—100 的读数，因此能帮助我们观察市场是否短期偏热、偏冷，以及情绪是否重新越过中性线。",
    howToRead: [
      "PSY 上穿 50 表示最近上涨天数开始多于下跌天数，短线情绪转强。",
      "PSY 下穿 50 表示最近下跌天数开始多于上涨天数，短线情绪转弱。",
      "PSY ≥ 75 表示短期偏热，说明上涨天数已经比较密集。",
      "PSY ≤ 25 表示短期偏冷，说明下跌天数已经比较密集。",
    ],
    caution:
      "PSY 不看涨跌幅大小，所以一根大阴线和一根小阴线都只算“下跌一天”。它适合看情绪频率，不能单独判断趋势力度，也不应把 75/25 当成绝对买卖线。",
    systemUsage:
      "当前系统已支持 PSY 多周期计算、PSY ≥ 75、PSY ≤ 25、上穿 50、下穿 50 标签，并支持列表筛选与详情页右侧展示。",
    illustration: "psy",
  },
  {
    id: "boll",
    title: "标准布林线 BOLL",
    subtitle: "波动通道：看价格相对均值是否偏离太远",
    status: "已接入",
    essence:
      "布林线的本质是一条中轨均线加上下两条波动边界。中轨代表近期价格重心，上下轨通常由标准差计算，代表价格围绕均值波动的正常范围。",
    formulas: ["MID = MA(收盘价, 20)", "σ = 最近 20 根收盘价的总体标准差", "UP = MID + 2σ；LOW = MID − 2σ", "%B = (收盘价 − LOW) ÷ (UP − LOW)；带宽 = (UP − LOW) ÷ MID"],
    why:
      "价格不会永远贴着均值走，也不会无限偏离均值。布林线把“均值”和“波动范围”画在同一张图上，因此能同时观察趋势方向、波动放大和价格是否过度偏离。",
    howToRead: [
      "价格沿中轨上方运行，说明结构偏强；长期在中轨下方运行，说明结构偏弱。",
      "通道收口代表波动变小，市场可能在蓄势。",
      "通道开口代表波动放大，可能进入趋势加速阶段。",
      "触碰上轨不必然卖出，触碰下轨也不必然买入，关键要看是否放量突破或快速回归。",
    ],
    caution:
      "布林线不是支撑压力的绝对边界。趋势很强时，价格可以长时间贴着上轨或下轨运行；震荡时，轨道又可能频繁被假突破。",
    systemUsage:
      "当前系统已支持 BOLL 多周期主图叠加、价格位置、收口/扩张、突破/跌破、回归轨内和沿轨运行标签；列表筛选统一使用日 K。",
    illustration: "boll",
  },
  {
    id: "bbiboll",
    title: "多空布林线 BBIBOLL",
    subtitle: "多周期价格重心：看中轨方向、价格结构与波动边界",
    status: "已接入",
    essence:
      "BBIBOLL 用 3、6、12、24 期四条均线的平均值 BBI 作为中轨，再围绕 BBI 建立波动通道。它比单一 20 日均线更强调短中期价格重心是否一致。",
    formulas: ["BBI = (MA3 + MA6 + MA12 + MA24) ÷ 4", "σBBI = 最近 11 根 BBI 的样本标准差", "UP = BBI + 6σBBI；LOW = BBI − 6σBBI"],
    why:
      "中轨方向反映多个周期价格重心的合力，收盘价在中轨上方或下方反映当前价格与这股合力的相对位置。通道收口时波动压缩，随后价格实体落在中轨哪一侧，可以作为方向观察线索；突破轨道则表示偏离显著，但不自动等于反转。",
    howToRead: [
      "中轨向上且收盘价在中轨上方，系统标为多头结构；中轨向下且收盘价在中轨下方，标为空头结构。",
      "收口阶段，阳线实体完整位于中轨上方或阴线实体完整位于中轨下方，会分别形成方向观察标签。",
      "上升结构突破上轨、下降结构跌破下轨，表示趋势与波动同时放大；需要观察能否延续。",
      "突破后 1—3 根回到轨内，或连续两根处在轨外，会分别标记回归和延续状态。",
    ],
    caution:
      "BBI 中轨向上不等于价格一定上涨，向下也不等于一定下跌。中轨方向与价格位置应组合阅读；轨外行情既可能是趋势加速，也可能是短期过度偏离。",
    systemUsage:
      "当前系统已支持 BBIBOLL 多周期主图切换、多空结构、收口中轨上下阳阴线、趋势突破/跌破、回归轨内与轨外延续标签；列表筛选统一使用日 K。",
    illustration: "bbiboll",
  },
];

function ManualIllustration({ type }: { type: IndicatorManual["illustration"] }) {
  if (type === "macd") return <MacdIllustration />;
  if (type === "kdj") return <KdjIllustration />;
  if (type === "psy") return <PsyIllustration />;
  if (type === "boll") return <BollIllustration />;
  return <BbiBollIllustration />;
}

function MacdIllustration() {
  const bars = [18, 26, 20, 10, -8, -22, -28, -16, 8, 20, 30, 24, 12, -6];
  const xForIndex = (index: number) => 58 + index * 29;

  return (
    <svg className="indicator-illustration" role="img" aria-label="MACD 指标图示" viewBox="0 0 520 300">
      <rect width="520" height="300" rx="18" fill="#f8fafc" />
      <rect x="36" y="28" width="448" height="100" rx="12" fill="#fff" stroke="#dbe4f0" />
      <rect x="36" y="148" width="448" height="112" rx="12" fill="#fff" stroke="#dbe4f0" />
      <path d="M58 96 C90 78 118 100 148 76 C180 52 210 72 238 60 C270 48 300 78 328 68 C360 56 398 42 458 50" fill="none" stroke="#3157d5" strokeWidth="4" strokeLinecap="round" opacity="0.72" />
      <path d="M58 102 C100 94 132 92 166 82 C204 70 234 72 268 70 C310 68 346 62 384 58 C418 54 442 54 458 56" fill="none" stroke="#f59f00" strokeWidth="3" strokeLinecap="round" />
      <text x="50" y="52" fill="#172033" fontSize="13" fontWeight="700">DIFF 蓝线 与 DEA 黄线</text>
      <line x1="52" y1="204" x2="468" y2="204" stroke="#94a3b8" strokeDasharray="5 5" />
      <text x="52" y="194" fill="#687386" fontSize="12">零轴</text>
      {bars.map((bar, index) => {
        const x = xForIndex(index);
        const height = Math.abs(bar);
        const y = bar > 0 ? 204 - height : 204;
        return (
          <rect key={index} x={x} y={y} width="15" height={height} rx="2" fill={bar > 0 ? "#e5484d" : "#16a36f"} />
        );
      })}
      <circle cx="292" cy="68" r="5" fill="#e5484d" />
      <text x="302" y="73" fill="#b4232a" fontSize="12" fontWeight="700">金叉后红柱放大</text>
      <text x="52" y="282" fill="#687386" fontSize="12">看法：MACD 不是预测器，它是在告诉你趋势动能正在增强还是减弱。</text>
    </svg>
  );
}

function KdjIllustration() {
  return (
    <svg className="indicator-illustration" role="img" aria-label="KDJ 指标图示" viewBox="0 0 520 300">
      <rect width="520" height="300" rx="18" fill="#f8fafc" />
      <rect x="38" y="36" width="444" height="206" rx="12" fill="#fff" stroke="#dbe4f0" />
      <rect x="54" y="60" width="412" height="34" rx="6" fill="#fee2e2" opacity="0.72" />
      <rect x="54" y="188" width="412" height="34" rx="6" fill="#dcfce7" opacity="0.82" />
      <line x1="54" y1="94" x2="466" y2="94" stroke="#e5484d" strokeDasharray="6 6" />
      <line x1="54" y1="188" x2="466" y2="188" stroke="#16a36f" strokeDasharray="6 6" />
      <text x="408" y="86" fill="#b4232a" fontSize="12" fontWeight="700">80 超买</text>
      <text x="408" y="214" fill="#08764f" fontSize="12" fontWeight="700">20 超卖</text>
      <path d="M62 198 C88 176 112 190 140 150 C168 110 196 92 224 124 C252 158 280 204 310 174 C338 142 362 84 394 74 C424 64 442 88 462 70" fill="none" stroke="#1992ff" strokeWidth="4" strokeLinecap="round" />
      <path d="M62 184 C94 174 126 170 158 146 C190 122 220 122 250 142 C284 164 316 166 348 132 C382 98 420 96 462 90" fill="none" stroke="#f59f00" strokeWidth="3" strokeLinecap="round" />
      <path d="M62 216 C96 184 122 224 154 140 C184 58 212 66 242 138 C274 222 304 230 334 158 C364 88 386 36 414 54 C442 72 452 132 462 46" fill="none" stroke="#a855f7" strokeWidth="3" strokeLinecap="round" opacity="0.82" />
      <text x="64" y="58" fill="#172033" fontSize="13" fontWeight="700">K / D / J 三线</text>
      <text x="52" y="270" fill="#687386" fontSize="12">看法：KDJ 更像短线温度计，J 线越极端，越要警惕情绪过热或过冷。</text>
    </svg>
  );
}

function PsyIllustration() {
  const values = [38, 42, 46, 54, 58, 67, 76, 82, 70, 62, 48, 35, 24, 30, 44, 52];
  const point = (value: number, index: number) => {
    const x = 58 + index * 27;
    const y = 220 - value * 1.65;
    return `${x},${y}`;
  };

  return (
    <svg className="indicator-illustration" role="img" aria-label="PSY 指标图示" viewBox="0 0 520 300">
      <rect width="520" height="300" rx="18" fill="#f8fafc" />
      <rect x="36" y="34" width="448" height="208" rx="12" fill="#fff" stroke="#dbe4f0" />
      <rect x="54" y="66" width="412" height="42" rx="8" fill="#fee2e2" opacity="0.74" />
      <rect x="54" y="178" width="412" height="42" rx="8" fill="#dcfce7" opacity="0.82" />
      <line x1="54" y1="96" x2="466" y2="96" stroke="#e5484d" strokeDasharray="6 6" />
      <line x1="54" y1="137.5" x2="466" y2="137.5" stroke="#94a3b8" strokeDasharray="6 6" />
      <line x1="54" y1="178.75" x2="466" y2="178.75" stroke="#16a36f" strokeDasharray="6 6" />
      <text x="390" y="88" fill="#b4232a" fontSize="12" fontWeight="700">75 短期偏热</text>
      <text x="390" y="130" fill="#687386" fontSize="12" fontWeight="700">50 情绪中线</text>
      <text x="390" y="202" fill="#08764f" fontSize="12" fontWeight="700">25 短期偏冷</text>
      <polyline
        points={values.map(point).join(" ")}
        fill="none"
        stroke="#3157d5"
        strokeWidth="4"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <circle cx="139" cy="130.9" r="5" fill="#e5484d" />
      <text x="150" y="126" fill="#b4232a" fontSize="12" fontWeight="700">上穿 50</text>
      <circle cx="355" cy="140.8" r="5" fill="#16a36f" />
      <text x="366" y="153" fill="#08764f" fontSize="12" fontWeight="700">下穿 50</text>
      <text x="58" y="58" fill="#172033" fontSize="13" fontWeight="700">PSY = 最近上涨根数占比</text>
      <text x="52" y="270" fill="#687386" fontSize="12">看法：PSY 读的是涨跌频率，50 是情绪分水岭，75/25 是短期过热或过冷提醒。</text>
    </svg>
  );
}

function BollIllustration() {
  return (
    <svg className="indicator-illustration" role="img" aria-label="布林线指标图示" viewBox="0 0 520 300">
      <rect width="520" height="300" rx="18" fill="#f8fafc" />
      <rect x="36" y="32" width="448" height="210" rx="12" fill="#fff" stroke="#dbe4f0" />
      <path d="M58 158 C106 116 152 130 196 112 C240 94 284 82 328 92 C372 102 416 74 462 58" fill="none" stroke="#3157d5" strokeWidth="3" strokeLinecap="round" opacity="0.35" />
      <path d="M58 192 C106 150 152 160 196 142 C240 124 284 112 328 122 C372 132 416 104 462 88" fill="none" stroke="#3157d5" strokeWidth="4" strokeLinecap="round" />
      <path d="M58 226 C106 184 152 190 196 172 C240 154 284 142 328 152 C372 162 416 134 462 118" fill="none" stroke="#3157d5" strokeWidth="3" strokeLinecap="round" opacity="0.35" />
      <path d="M58 196 C86 188 110 174 138 184 C168 196 190 152 218 146 C246 140 274 126 302 130 C330 134 356 104 386 96 C416 88 438 82 462 78" fill="none" stroke="#e5484d" strokeWidth="4" strokeLinecap="round" />
      <circle cx="386" cy="96" r="6" fill="#e5484d" />
      <text x="396" y="101" fill="#b4232a" fontSize="12" fontWeight="700">触及上轨</text>
      <text x="58" y="58" fill="#172033" fontSize="13" fontWeight="700">上轨 / 中轨 / 下轨</text>
      <text x="338" y="216" fill="#687386" fontSize="12">开口变大 = 波动放大</text>
      <path d="M330 194 L448 124" stroke="#94a3b8" strokeDasharray="4 5" />
      <text x="52" y="270" fill="#687386" fontSize="12">看法：布林线把均值和波动范围放在一起，重点看通道收缩、开口和价格是否快速回归。</text>
    </svg>
  );
}

function BbiBollIllustration() {
  return (
    <svg className="indicator-illustration" role="img" aria-label="多空布林线指标图示" viewBox="0 0 520 300">
      <rect width="520" height="300" rx="18" fill="#f8fafc" />
      <rect x="36" y="32" width="448" height="210" rx="12" fill="#fff" stroke="#dbe4f0" />
      <path d="M58 196 C112 182 152 164 198 160 C250 156 286 130 330 108 C374 86 414 76 462 58" fill="none" stroke="#0f9f72" strokeWidth="4" strokeLinecap="round" />
      <path d="M58 158 C112 144 152 128 198 124 C250 120 286 94 330 72 C374 50 414 46 462 40" fill="none" stroke="#e5484d" strokeWidth="2.5" strokeLinecap="round" opacity="0.55" />
      <path d="M58 234 C112 220 152 200 198 196 C250 192 286 166 330 144 C374 122 414 106 462 76" fill="none" stroke="#16a36f" strokeWidth="2.5" strokeLinecap="round" opacity="0.55" />
      <path d="M58 212 C92 204 124 194 158 180 C192 166 222 174 252 150 C284 124 310 128 342 100 C374 72 406 84 462 54" fill="none" stroke="#3157d5" strokeWidth="4" strokeLinecap="round" />
      <circle cx="342" cy="100" r="6" fill="#3157d5" />
      <text x="352" y="104" fill="#3157d5" fontSize="12" fontWeight="700">中轨上方阳线</text>
      <text x="58" y="58" fill="#172033" fontSize="13" fontWeight="700">BBI 中轨方向 + 上下波动轨</text>
      <text x="58" y="84" fill="#08764d" fontSize="12">中轨向上、收盘价在中轨上 = 多头结构</text>
      <text x="52" y="270" fill="#687386" fontSize="12">看法：BBIBOLL 先看多周期中轨方向，再看价格在中轨哪一侧和轨外行为。</text>
    </svg>
  );
}

export function IndicatorManualPage() {
  return (
    <div className="indicator-manual-page">
      <header className="manual-hero">
        <div>
          <p className="page-kicker">MANUAL / INDICATORS</p>
          <h1>关键指标介绍手册</h1>
          <p>
            这页不是让我们机械背“金叉买、死叉卖”，而是把每个指标的本质说清楚：它在测量什么、为什么有用、什么时候容易失真。
          </p>
        </div>
        <aside className="manual-principle-card" aria-label="阅读原则">
          <strong>阅读原则</strong>
          <span>先理解市场含义，再看信号结论。</span>
          <span>单个指标只提供证据，不直接等于买卖点。</span>
        </aside>
      </header>

      <section className="manual-index" aria-label="指标目录">
        {indicatorManuals.map((indicator) => (
          <a key={indicator.id} href={`#${indicator.id}`}>
            <span>{indicator.title}</span>
            <small>{indicator.subtitle}</small>
          </a>
        ))}
      </section>

      <section className="manual-card-grid" aria-label="指标说明">
        {indicatorManuals.map((indicator) => (
          <article id={indicator.id} className="manual-card" key={indicator.id}>
            <div className="manual-card-content">
              <div className="manual-card-heading">
                <div>
                  <span className="manual-status">{indicator.status}</span>
                  <h2>{indicator.title}</h2>
                  <p>{indicator.subtitle}</p>
                </div>
              </div>

              <dl className="manual-explain-list">
                <div>
                  <dt>指标本质</dt>
                  <dd>{indicator.essence}</dd>
                </div>
                <div>
                  <dt>计算公式</dt>
                  <dd>
                    <ul className="manual-formulas">
                      {indicator.formulas.map((formula) => <li key={formula}>{formula}</li>)}
                    </ul>
                  </dd>
                </div>
                <div>
                  <dt>为什么能说明问题</dt>
                  <dd>{indicator.why}</dd>
                </div>
                <div>
                  <dt>怎么看</dt>
                  <dd>
                    <ul>
                      {indicator.howToRead.map((item) => (
                        <li key={item}>{item}</li>
                      ))}
                    </ul>
                  </dd>
                </div>
                <div>
                  <dt>常见误区</dt>
                  <dd>{indicator.caution}</dd>
                </div>
                <div>
                  <dt>系统中怎么用</dt>
                  <dd>{indicator.systemUsage}</dd>
                </div>
              </dl>
            </div>
            <div className="manual-visual-panel">
              <ManualIllustration type={indicator.illustration} />
            </div>
          </article>
        ))}
      </section>

      <p className="manual-disclaimer">技术指标仅用于辅助分析，不构成投资建议。真正的交易判断需要结合行情环境、个股基本面、风险承受能力和仓位管理。</p>
    </div>
  );
}
