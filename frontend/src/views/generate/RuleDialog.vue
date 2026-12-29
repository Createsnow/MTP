<template>
  <el-dialog :model-value="modelValue" :title="slot === 2 ? t('generate.dual.ruleTitle') : t('generate.rule.dialogTitle')" width="960px" class="rule-dlg"
    @update:model-value="(v: boolean) => emit('update:modelValue', v)" @open="onOpen">
    <!-- 默认在自定义页签：SN 由组件按顺序拼成，默认「单据编号后 7 位 + 流水」（本 PI 已生成的号还在时沿用已用的前缀）；不放说明文字 -->
    <div class="top">
      <el-radio-group v-model="mode" @change="(v: any) => v === 'CUSTOM' && schedule()">
        <el-radio-button value="CUSTOM">{{ t("generate.rule.custom") }}</el-radio-button>
        <el-radio-button value="LIBRARY" :disabled="!options.length">{{ t("generate.rule.library") }}</el-radio-button>
      </el-radio-group>
      <!-- 图例：组件按「保存时定值 / 流水 / 按物料行取值」着色 -->
      <div v-if="mode === 'CUSTOM'" class="legend">
        <span v-for="k in LEGEND" :key="k"><i class="sw" :class="`c-${k}`" />{{ t(`generate.rule.legend.${k}`) }}</span>
      </div>
    </div>

    <template v-if="mode === 'LIBRARY'">
      <el-input v-model="kw" clearable prefix-icon="Search" class="mb" />
      <!-- 一个前缀一条规则：点选即选前缀，按本 PI 用它时的配置填进「自定义」，在那里改。
           每条一行：编码 ｜ 前缀 ｜ 进制 ｜ 后缀 ｜ 开始 SN ｜ 当前最大 SN（按本 PI 用它时的版本；还没生成过号时开始 SN
           为从流水 1 起的示例、置灰），行尾为本 PI 用它时的处理（推荐、共用前缀、识别码） -->
      <div class="rule-list">
        <div class="it hd">
          <span />
          <span>{{ t("generate.rule.listCol.code") }}</span>
          <span>{{ t("generate.rule.sec.PRE") }}</span>
          <span>{{ t("generate.rule.base") }}</span>
          <span>{{ t("generate.rule.sec.SUF") }}</span>
          <span>{{ t("generate.rule.listCol.start") }}</span>
          <span>{{ t("generate.rule.listCol.max") }}</span>
          <span />
        </div>
        <div v-for="o in filtered" :key="o.rule_id" class="it" :class="{ on: picked?.rule_id === o.rule_id }" tabindex="0"
          @click="pick(o)" @keyup.enter="pick(o)">
          <span class="radio" />
          <b class="c sn-mono" :title="o.rule_code">{{ o.rule_code }}</b>
          <span class="c sn-mono" :title="o.inc?.prefix || o.prefix">{{ o.inc?.prefix || o.prefix }}</span>
          <span class="c">{{ o.custom?.base ? t("generate.rule.baseN", { n: o.custom.base }) : "—" }}</span>
          <span class="c sn-mono" :title="o.custom?.suffix">{{ o.custom?.suffix || "—" }}</span>
          <span class="c sn-mono" :class="{ sample: o.start_sample }" :title="o.start_sample ? t('generate.rule.listCol.startSample') : o.start_sn">{{ o.start_sn || "—" }}</span>
          <span class="c sn-mono" :title="o.max_sn">{{ o.max_sn || "—" }}</span>
          <span class="tags">
            <!-- 字符表不是该进制默认字符表：标「自定义字符表」，悬停显示完整字符表（进制列太窄，放在标签列） -->
            <el-tag v-if="o.custom?.charset" size="small" type="warning" class="sn-mono" :title="o.custom.charset">{{ t("generate.rule.charsetTag") }}</el-tag>
            <el-tag v-if="o.recommended" size="small" type="success">{{ t("generate.rule.recommended") }}</el-tag>
            <!-- 最近一次生成的用途与本次选的不同（另一用途、现在没有号，仍可选；排在本用途的规则之后） -->
            <el-tag v-if="o.role && o.role !== (slot === 2 ? 2 : 1)" size="small" type="info" :title="t('generate.rule.roleTip')">{{ t(o.role === 2 ? "generate.rule.roleSecond" : "generate.rule.roleFirst") }}</el-tag>
            <el-tag v-if="o.plan" size="small" type="info">{{ t(`generate.plan.${o.plan}`) }}</el-tag>
            <!-- 识别码：本 PI 将用的号段前缀（只预显示）；取不到值时（已用完须改前缀等）标红 -->
            <el-tag v-if="o.inc_error" size="small" type="danger">{{ incErrorText(o.inc_error) }}</el-tag>
            <el-tag v-else-if="o.inc?.prefix" size="small" type="success" class="sn-mono">{{ t("generate.rule.incWill", { prefix: o.inc.prefix }) }}</el-tag>
          </span>
        </div>
        <div v-if="!filtered.length" class="empty">{{ t("common.empty") }}</div>
      </div>
    </template>

    <!-- 自定义：SN 组成（组件按顺序拼成；保存时换算成前缀 / 流水 / 米数 / 单位 / 后缀，见 snParts.js）。
         上方常用格式一键套用；示例按「前缀（流水之前）/ 流水 / 后缀（流水之后）」分段；
         左侧组件库添加到前缀或后缀，右侧组件清单按三段逐行改参数、上移 / 下移（越过流水即换段）、删除。
         弹窗只放控件与数据，不放说明文字 -->
    <div v-else class="parts-box">
      <!-- 规则编码：新前缀时可改（默认 8 位时间哈希，留空也按时间哈希，不校验是否与已有编码相同），生成成功后按它存入
           规则库；前缀已有规则时为那条规则的编码（一个前缀一条规则），只读。后面是结果提示与来自哪条规则 -->
      <div class="outcome">
        <span class="lb">{{ t("generate.rule.ruleCode") }}</span>
        <el-input v-if="codeEditable" v-model.trim="ruleCode" :maxlength="64" size="small" class="w200 mono-in" clearable
          :placeholder="t('generate.rule.ruleCodePh')" />
        <el-input v-else :model-value="outcome?.code" size="small" class="w200 mono-in" disabled />
        <span v-if="codeError" class="err">{{ codeError }}</span>
        <el-tag v-if="outcome" size="small" :type="outcome.kind === 'NEW' ? 'warning' : 'success'">{{ t(`generate.rule.outcome.${outcome.kind}`, outcome) }}</el-tag>
        <span v-if="fromRule" class="muted">{{ t("generate.rule.fromRule", { code: fromRule.rule_code }) }}</span>
      </div>
      <div class="tpls">
        <span class="lb">{{ t("generate.rule.tpls") }}</span>
        <button v-for="k in TPL_KEYS" :key="k" type="button" class="tpl" :class="{ on: tplOn === k }" @click="applyTpl(k)">
          {{ t(`generate.rule.tpl.${k}`) }}
        </button>
      </div>

      <!-- 示例：上排为组成（各组件的取值，悬停清单行时高亮），下排为最小号 / 最大号（取自 /rules/preview） -->
      <div class="prev">
        <div class="big">
          <span v-for="g in bigGroups" :key="g.key" class="grp" :class="`g-${g.key}`">
            <span class="segs">
              <span v-for="s in g.segs" :key="s.id" class="bs" :class="[`c-${s.type}`, { hot: s.id === hot }]">
                <span class="n">{{ s.no }}</span><span class="v sn-mono">{{ s.text }}</span>
              </span>
            </span>
            <span class="br" />
            <span class="gt">{{ t(`generate.rule.sec.${g.key}`) }}</span>
          </span>
        </div>
        <div class="sample">
          <span class="lb">{{ t("generate.rule.sample") }}</span>
          <span v-if="errorText" class="err">{{ errorText }}</span>
          <span v-else-if="sample.error" class="err">{{ sample.error }}</span>
          <template v-else-if="sample.min">
            <span v-for="[label, s] in sampleRows" :key="label" class="rng">
              <span class="lb">{{ label === "sampleTop" ? t("generate.rule.sampleTop", { len: seqPart?.len }) : t(`generate.rule.${label}`) }}</span>
              <span class="sn sn-mono"><template v-if="s.segs"><span v-for="(g, j) in s.segs" :key="j" :class="g.cls && `s-${g.cls}`">{{ g.text }}</span></template><template v-else>{{ s.sn }}</template></span>
            </span>
          </template>
          <span v-else class="muted">—</span>
        </div>
        <!-- 重号风险（2026-12-15）：不拦，生成时逐号查重，重号在确认生成时列出、可跳过 -->
        <el-alert v-if="risks.length" type="warning" :closable="false" show-icon class="mt" :title="t('dupSn.riskTitle')">
          <div v-for="(x, i) in risks" :key="i">{{ x }}</div>
        </el-alert>
        <!-- 流水容量（2026-12-16）：同一前缀各格式共用计数器，前缀最大号已到本格式上限时提示（不拦） -->
        <el-alert v-if="capacity" type="warning" :closable="false" show-icon class="mt" :title="t('dupSn.capTitle')">
          <div>{{ capacity }}</div>
        </el-alert>
      </div>

      <div class="cols">
        <!-- 组件库：固定字符、取单据·日期按「添加到」放进前缀或后缀；米数、单位只能在后缀；已有的置灰 -->
        <div class="lib">
          <span class="gl">{{ t("generate.rule.addTo") }}</span>
          <el-radio-group v-model="target" size="small" class="tg">
            <el-radio-button value="PRE">{{ t("generate.rule.sec.PRE") }}</el-radio-button>
            <el-radio-button value="SUF">{{ t("generate.rule.sec.SUF") }}</el-radio-button>
          </el-radio-group>
          <template v-for="g in GROUPS" :key="g.key">
            <span class="gl">{{ t(`generate.rule.group.${g.key}`) }}</span>
            <button v-for="k in g.kinds" :key="k" type="button" class="it" :disabled="!!addBlock[k]"
              :title="addBlock[k] ? reasonText(addBlock[k]) : undefined" @click="addPart(k)">
              <span>＋ {{ t(`generate.rule.part.${k}`) }}</span>
              <small v-if="addBlock[k] === 'TAKEN'">{{ t("generate.rule.taken") }}</small>
              <small v-else-if="k === 'ATTACH'">{{ t("generate.rule.toBeforeSeq") }}</small>
              <small v-else-if="g.key === 'LINE'">{{ t("generate.rule.toSuf") }}</small>
            </button>
          </template>
        </div>

        <!-- 组件清单：前缀 / 流水 / 后缀三段，序号与示例上的序号对应 -->
        <div class="list">
          <div class="lh">
            <span>{{ t("generate.rule.col.NO") }}</span><span>{{ t("generate.rule.col.PART") }}</span><span>{{ t("generate.rule.col.SET") }}</span>
            <span>{{ t("generate.rule.col.VAL") }}</span><span class="r">{{ t("generate.rule.col.OPS") }}</span>
          </div>
          <template v-for="sec in sections" :key="sec.key">
            <div class="sh" :class="`sh-${sec.key}`">
              <b>{{ t(`generate.rule.sec.${sec.key}`) }}</b>
              <span class="lb">{{ t(`generate.rule.secHint.${sec.key}`) }}</span>
              <span v-if="sec.key !== 'SEQ'" class="sv sn-mono">{{ sec.text || "—" }}</span>
              <span v-if="sec.key === 'PRE'" class="cnt" :class="{ bad: built.spec.prefix.length > PREFIX_MAX }">
                {{ t("generate.rule.prefixLen", { n: built.spec.prefix.length, max: PREFIX_MAX }) }}
              </span>
            </div>
            <div v-if="!sec.rows.length" class="empty-row">{{ t("generate.rule.none") }}</div>
            <div v-for="{ p, i } in sec.rows" :key="p.id" class="row" :class="{ hot: p.id === hot, 'is-seq': p.kind === 'SEQ' }"
              @mouseenter="hot = p.id" @mouseleave="hot = null">
              <span class="no">{{ i + 1 }}</span>
              <span class="kt" :class="`c-${chipType(p.kind)}`">{{ t(`generate.rule.part.${p.kind}`) }}
                <el-tooltip v-if="p.kind === 'INC'" placement="top" :content="t('generate.rule.incTip')">
                  <el-icon class="q"><QuestionFilled /></el-icon>
                </el-tooltip>
                <el-tooltip v-if="p.kind === 'ATTACH'" placement="top" :content="t('generate.rule.attachTip')">
                  <el-icon class="q"><QuestionFilled /></el-icon>
                </el-tooltip>
              </span>
              <span class="set">
                <template v-if="p.kind === 'TEXT'">
                  <el-input v-model="p.text" :maxlength="TEXT_MAX" size="small" class="w180 mono-in" :placeholder="t('generate.rule.text')" />
                </template>
                <template v-else-if="p.kind === 'SEP'">
                  <el-radio-group v-model="p.text" size="small" class="mono-seg">
                    <el-radio-button v-for="s in SEPS" :key="s" :value="s">{{ s }}</el-radio-button>
                  </el-radio-group>
                </template>
                <template v-else-if="p.kind === 'PI' || p.kind === 'BILL'">
                  <el-radio-group v-model="p.cut" size="small">
                    <el-radio-button v-for="c in CUTS" :key="c" :value="c">{{ t(`generate.rule.cut.${c}`) }}</el-radio-button>
                  </el-radio-group>
                  <span v-if="p.cut !== 'ALL'" class="fi">
                    {{ t("generate.rule.digits") }}
                    <el-input-number v-model="p.n" :min="1" :max="64" :step="1" step-strictly size="small" class="w100" />
                  </span>
                </template>
                <template v-else-if="p.kind === 'DATE'">
                  <span class="fi">
                    <el-date-picker v-model="p.date" type="date" value-format="YYYY-MM-DD" :clearable="false" size="small" style="width: 132px" />
                    <el-button link type="primary" size="small" @click="p.date = today()">{{ t("generate.rule.today") }}</el-button>
                  </span>
                  <el-radio-group v-model="p.fmt" size="small" class="mono-seg">
                    <el-radio-button v-for="f in DATE_FMTS" :key="f" :value="f" :title="t(`generate.rule.dateFmt.${f}`)">{{ f }}</el-radio-button>
                  </el-radio-group>
                </template>
                <template v-else-if="p.kind === 'SEQ'">
                  <!-- 流水组件（2026-12-01）：行上只显示设置结果（进制 · 位数 · 自动突破 · 起始号 · 字符表），点「修改」在浮窗里改；
                       浮窗里的改动暂存，点「确认」才生效，「取消」或点击外部放弃。前缀已归属本 PI 时进制、位数、字符表锁定
                       （浮窗里置灰，悬停显示原因），起始号仍可改；自动突破按前缀统一设置（已登记时置灰） -->
                  <span class="seq-sum" :title="locked ? lockTitle : undefined">
                    <span>{{ t("generate.rule.baseN", { n: p.base }) }}</span>
                    <i>·</i><span>{{ t("generate.rule.seqLenN", { n: p.len }) }}</span>
                    <i>·</i><span :class="{ off: !p.grow }">{{ t(p.grow ? "generate.rule.seqGrow" : "generate.rule.seqGrowOff") }}</span>
                    <i>·</i><span>{{ t("generate.rule.seqStartN", { n: p.start ?? startMin }) }}</span>
                    <i>·</i><span :class="{ cs: !!p.charset }" :title="p.charset || undefined">
                      {{ t("generate.rule.charsetState", { s: t(p.charset ? "generate.rule.charsetCustom" : "generate.rule.charsetDefault") }) }}</span>
                    <el-icon v-if="locked" class="lk"><Lock /></el-icon>
                  </span>
                  <el-popover v-model:visible="sdOpen" trigger="click" placement="bottom-start" :width="540" @show="sdLoad(p)">
                    <template #reference>
                      <el-button link type="primary" size="small">{{ t("generate.rule.seqEdit") }}</el-button>
                    </template>
                    <div class="sd-pop">
                      <div class="sd-hd">{{ t("generate.rule.seqEditTitle") }}</div>
                      <div class="sd-row" :title="lockTitle">
                        <span class="lb">{{ t("generate.rule.base") }}</span>
                        <el-radio-group :model-value="sd.base" size="small" class="mono-seg" :disabled="!!locked" @update:model-value="sdBase">
                          <el-radio-button v-for="b in BASES" :key="b" :value="b">{{ b }}</el-radio-button>
                        </el-radio-group>
                      </div>
                      <div class="sd-row" :title="lockTitle">
                        <span class="lb">{{ t("generate.rule.seqLen") }}</span>
                        <el-input-number v-model="sd.len" :min="1" :max="SEQ_LEN_MAX" :step="1" step-strictly size="small" class="w100" :disabled="!!locked" />
                      </div>
                      <!-- 上限自动突破（默认开启）：流水用完位数后自动加位（4 位用到 9999 后接 5 位 10000，以此类推）；
                           关闭时保持原逻辑（位数按订单数量定，用完报规则位数已用尽）。按前缀统一设置：前缀第一次被选时按这里的选择，
                           之后只能在规则库改（这里置灰） -->
                      <div class="sd-row">
                        <span class="lb">{{ t("generate.rule.seqGrow") }}</span>
                        <el-tooltip placement="top" :content="t(growLocked ? 'generate.rule.seqGrowLocked' : 'generate.rule.seqGrowPrefix')">
                          <el-switch :model-value="sd.grow" size="small" :disabled="growLocked" @update:model-value="sdGrow" />
                        </el-tooltip>
                      </div>
                      <!-- 起始号（十进制流水）：下限 startMin ～ 最大流水，默认为下限；等于下限时按未指定保存（start = null，请求体与原来相同）。
                           新前缀下限为 1，本 PI 已用这个前缀时为接续的下一个号（前缀最大号 + 1） -->
                      <!-- 第二 SN（slot 2）：跟随第一 SN 时不用起始号，独立编号时才按它起编（2026-12-28，悬停提示） -->
                      <div class="sd-row" :title="slot === 2 ? t('generate.rule.seqStart2Hint') : undefined">
                        <span class="lb">{{ t("generate.rule.seqStart") }}</span>
                        <el-input-number :model-value="sd.start ?? startMin" :min="startMin" :max="maxSeq(sd)" value-on-clear="min" :step="1"
                          step-strictly size="small" class="w140"
                          @update:model-value="(v: any) => (sd.start = Number(v) > startMin ? Number(v) : null)" />
                      </div>
                      <!-- 字符表（只能是数字和大写字母，输入小写自动转大写；空 = 该进制默认字符表，首字符用于左侧补位） -->
                      <div class="sd-row top" :title="lockTitle">
                        <span class="lb">{{ t("generate.rule.charset") }}</span>
                        <div class="sd-cs">
                          <div class="sd-cs-in">
                            <el-input :model-value="sd.charset" size="small" class="sn-mono" :placeholder="charsetOf(sd.base, '')" :disabled="!!locked"
                              @update:model-value="(v: string) => (sd.charset = v.toUpperCase())" />
                            <el-button size="small" :disabled="!!locked || !sd.charset" @click="sd.charset = ''">{{ t("generate.rule.charsetReset") }}</el-button>
                          </div>
                          <div class="sd-meta">
                            <span class="cnt" :class="{ bad: sdCsErr === 'LENGTH' }">{{ charsetOf(sd.base, sd.charset).length }} / {{ sd.base }}</span>
                            <span v-if="sdCsErr" class="bad">{{ t(`generate.rule.err.CHARSET_${sdCsErr}`, { base: sd.base }) }}</span>
                          </div>
                          <div class="sd-meta">{{ t("generate.rule.charsetPad") }}</div>
                        </div>
                      </div>
                      <!-- 流水示例（本地按暂存的设置算）：起始号 ～ 本位数最大；开启自动突破时另带突破后的第一个号 -->
                      <div class="sd-row">
                        <span class="lb">{{ t("generate.rule.seqSample") }}</span>
                        <span class="sn-mono sd-sample">
                          {{ sdSample.min }} ～ {{ sdSample.max }}
                          <template v-if="sdSample.brk">　{{ t("generate.rule.seqSampleBrk", { s: sdSample.brk }) }}</template>
                        </span>
                      </div>
                      <div v-if="sdGrowDup" class="sd-warn">{{ t("generate.rule.growNoSep") }}</div>
                      <div v-if="seqShort(sd)" class="sd-warn">
                        {{ t("generate.rule.seqTooShort", { need, max: maxSeq(sd), len: sd.len, base: sd.base }) }}
                      </div>
                      <div class="sd-ft">
                        <el-button size="small" @click="sdOpen = false">{{ t("common.cancel") }}</el-button>
                        <el-button size="small" type="primary" :disabled="!!sdCsErr" @click="sdSave(p)">{{ t("common.confirm") }}</el-button>
                      </div>
                    </div>
                  </el-popover>
                  <!-- 自动突破开启、流水后紧跟的字符可能出现在流水里（如米数前不填分隔符）：加位前后可能重号，只提示、不拦 -->
                  <span v-if="growDup" class="fi seq-short">{{ t("generate.rule.growNoSep") }}</span>
                  <span v-if="seqShort(p)" class="fi seq-short">
                    {{ t("generate.rule.seqTooShort", { need, max: maxSeq(p), len: p.len, base: p.base }) }}
                  </span>
                </template>
                <template v-else-if="p.kind === 'INC'">
                  <!-- 识别码：只能填数字，范围 0–999；位数为结束值的位数，不足补 0。值由后台按客户编码下的 PI 依次取（只预显示） -->
                  <span class="fi">
                    {{ t("generate.rule.incRange") }}
                    <el-input-number v-model="p.start" :min="0" :max="INC_MAX" :step="1" step-strictly size="small" class="w100" />
                    ~
                    <el-input-number v-model="p.end" :min="0" :max="INC_MAX" :step="1" step-strictly size="small" class="w100" />
                  </span>
                  <span v-if="incPreview?.prefix && !incPreview.error" class="fi sn-mono">{{ t("generate.rule.incWill", { prefix: incPreview.prefix }) }}</span>
                  <!-- 适用客户：只能选已同步的订单客户，须含本 PI 的客户；前缀已有规则时这里的增删在本 PI 生成成功后才生效 -->
                  <span class="fi">
                    {{ t("generate.rule.incCustomers") }}
                    <el-select v-model="incCustomers" multiple filterable remote :remote-method="searchCust" :loading="custSearching"
                      size="small" class="w260" collapse-tags collapse-tags-tooltip :max-collapse-tags="3">
                      <el-option v-for="c in custOptions" :key="c" :label="c" :value="c" :disabled="c === piCustomer" />
                    </el-select>
                    <el-tag v-if="custPending" size="small" type="warning" effect="plain">{{ t("generate.rule.incAfterGen") }}</el-tag>
                  </span>
                  <!-- 改选已释放的号段（原 PI 的客户已移出适用客户、号已全删掉）；不选为取下一个值 -->
                  <span v-if="incFree.length || incPick != null" class="fi">
                    {{ t("generate.rule.incPick") }}
                    <el-select v-model="incPick" clearable size="small" class="w140" :placeholder="t('generate.rule.incPickNext')">
                      <el-option v-for="f in incFree" :key="f.value" :label="f.prefix" :value="f.value" />
                    </el-select>
                  </span>
                </template>
                <template v-else-if="p.kind === 'ATTACH'">
                  <!-- 附件项次：取物料行的附件项次原样（不补 0），前、后连接符默认 -，都可以不填；后连接符不填（或以数字、
                       小数点开头）时提示可能重号（不拦）。所选单据已按这个前缀出过号时按号上的连接符锁定，置灰
                       （2026-12-16 变更（六）起按单据锁定，原来按前缀） -->
                  <span class="fi" :title="attachLockTitle">
                    {{ t("generate.rule.attachHead") }}
                    <el-input v-model="p.head" :maxlength="SEP_MAX" size="small" class="w80 mono-in" :disabled="!!attachFmt"
                      :placeholder="t('common.optional')" />
                  </span>
                  <span class="fi" :title="attachLockTitle">
                    {{ t("generate.rule.attachTail") }}
                    <el-input v-model="p.tail" :maxlength="SEP_MAX" size="small" class="w80 mono-in" :disabled="!!attachFmt"
                      :placeholder="t('common.optional')" />
                  </span>
                  <span v-if="attachDup" class="fi seq-short">{{ t("generate.rule.attachNoSep") }}</span>
                </template>
                <template v-else-if="p.kind === 'LEN'">
                  <span class="fi">
                    {{ t("generate.rule.lengthPad") }}
                    <el-input-number v-model="p.pad" :min="0" :max="PAD_MAX" :step="1" step-strictly size="small" class="w100" />
                  </span>
                </template>
                <span v-else>{{ t("generate.rule.unitFromLine") }}</span>
              </span>
              <span class="rv sn-mono" :class="{ blank: !chipValue(p) }" :title="chipValue(p)">{{ chipValue(p) || t("generate.rule.blank") }}</span>
              <!-- 流水不能移动、删除（必须且只有一个）；上移 / 下移放不下时置灰 -->
              <span class="acts">
                <template v-if="p.kind !== 'SEQ'">
                  <el-button link :icon="Top" :disabled="!canMove(i, -1)" :aria-label="t('generate.rule.moveUp')" :title="t('generate.rule.moveUp')" @click="moveRow(i, -1)" />
                  <el-button link :icon="Bottom" :disabled="!canMove(i, 1)" :aria-label="t('generate.rule.moveDown')" :title="t('generate.rule.moveDown')" @click="moveRow(i, 1)" />
                  <el-button link type="danger" :icon="Delete" :aria-label="t('common.delete')" :title="t('common.delete')" @click="removeRow(i)" />
                </template>
              </span>
            </div>
          </template>
        </div>
      </div>
    </div>

    <!-- 底部：左「恢复默认」（自定义页签）、「使用 PI 默认规则」（所选单据清掉单据规则、改用本 PI 的默认规则；本 PI 已有默认规则时），
         右取消、确定 -->
    <template #footer>
      <div class="foot">
        <span>
          <el-button v-if="mode === 'CUSTOM'" link type="primary" @click="resetParts">{{ t("generate.rule.resetParts") }}</el-button>
          <el-button v-if="hasDefault" link type="primary" :loading="busy === 'default'" @click="useDefault">{{ t("generate.rule.useDefault") }}</el-button>
        </span>
        <span>
          <el-button @click="emit('update:modelValue', false)">{{ t("common.cancel") }}</el-button>
          <el-button type="primary" :loading="busy === 'save'" :disabled="!canSave" @click="save">{{ t("common.confirm") }}</el-button>
        </span>
      </div>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed, h, reactive, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { ElMessage, ElMessageBox } from "element-plus";
import { Bottom, Delete, Lock, QuestionFilled, Top } from "@element-plus/icons-vue";
import { api } from "@/api";
import { capacityLine, fmtText, riskLines } from "./dupRisk";
import { ApiError } from "@/api/http";
import { BASES } from "@/constants";
import { useTime } from "@/composables/useTime";
import { translateApiError } from "@/i18n";
import {
  CUTS, DATE_FMTS, INC_MAX, PAD_MAX, PREFIX_MAX, SEP_MAX, SEPS, SEQ_LEN_MAX, TEMPLATES, TEXT_MAX,
  SEQ_LEN_DEFAULT, addIndex, attachText, attachWarn, blockReason, charsetError, charsetOf, growWarn, fromSpec, insertAt, maxSeqOf, moveTo,
  newErrors, newPart, normCharset, partValue,
  partsSig, sampleSegments,
  seqLenFor, seqNeed, seqText as seqTextOf, textPart, todayIn, toSpec,
} from "@/snParts.js";
import type { CustomRule, OrderLine } from "@/types/api";

/** ctx.rule_prefix（见 rules.pi_prefix）：custom = 本 PI 已生成的号还在时所用前缀的格式，prefix 为这个前缀；
 *  还没有生成的号（或已全部删掉）时 custom 为 null，prefix 为 PI 第一张单据编码后 7 位（没有点选的单据时才用）。 */
/** 本 PI 规则登记（rules.pi_prefix）：registered 已登记；seq_grow 为前缀的自动突破开关 */
type RulePrefix = { prefix: string; custom: CustomRule | null; seq_grow?: boolean; registered?: boolean; rule_code?: string | null };
/** SN 组成的一个组件（见 snParts.js） */
type Part = {
  id: number; kind: string; text?: string; cut?: string; n?: number; fmt?: string; date?: string;
  base?: number; len?: number; charset?: string; start?: number | null; grow?: boolean; pad?: number; end?: number; head?: string;
  tail?: string;
};
/** 识别码的预显示（/rules/preview 的 inc，见 rules.preview）：本 PI 将取的值、号段前缀；取不到值时 error 为原因；
 *  current 为已生效的适用客户（前缀还没有规则时为 null），free 为已释放、可以改选的号段 */
type IncPreview = {
  text?: string | null; prefix?: string | null; error?: { code: string; message: string; params?: Record<string, unknown> } | null;
  current?: string[] | null; free?: { value: number; text: string; prefix: string; pi_no: string }[];
};
/** 流水组件的进制、位数、上限自动突破（组件本身或浮窗里暂存的设置） */
type SeqCfg = { base?: number; len?: number; grow?: boolean };
type Seg = { text: string; cls: string };
type Sample = { sn: string; segs: Seg[] | null };
/** 分段：前缀（流水之前；带附件项次时为附件项次之前）/ 附件项次（附件项次及它与流水之间的固定字符，有附件项次时才有）/
 *  流水 / 后缀（流水之后，含米数、单位） */
type SecKey = "PRE" | "ATT" | "SEQ" | "SUF";
/** prefixLocked：本 PI 已占用的前缀 → 用过的格式（ctx.prefix_locked，见 rules.pi_prefix_locked）：默认格式与附件项次连接符的默认值；
 *  billFormats：本 PI 有号的单据 → 号上的前缀、流水格式与附件项次段（ctx.bill_formats，2026-12-16 起进制、流水位数、字符表
 *  与附件项次段按单据锁定，所选单据有号时才置灰）；
 *  nextSeq：本 PI 接续的下一个号（ctx.counter.next_seq），已用前缀时起始号的下限；
 *  piQuota：本 PI 全部物料行还可生成的数量之和（各行订单数量 − 本单已生成），按它定流水位数的默认值 */
const props = defineProps<{
  modelValue: boolean; pi: string; lines: OrderLine[]; options: any[]; rulePrefix?: RulePrefix; nextSeq?: number; piQuota?: number;
  prefixLocked?: Record<string, CustomRule>;
  billFormats?: Record<string, {
    prefix: string; base: number; seq_len: number; charset: string; with_attach?: boolean; attach_head?: string; attach_tail?: string;
  }>;
  /** 2 = 第二 SN 的规则（双 SN 的 PI；规则、默认前缀、锁定前缀取 ctx.rule2）；不给为第一 SN */
  slot?: number;
  /** 本 PI 已有默认规则：显示「使用 PI 默认规则」（所选单据清掉单据规则） */
  hasDefault?: boolean;
}>();
const emit = defineEmits<{ (e: "update:modelValue", v: boolean): void; (e: "saved"): void }>();
const { t } = useI18n();
/** 规则编码格式：1–64 位字母、数字、_ 或 -（同后台） */
const RULE_CODE_RE = /^[A-Za-z0-9_-]{1,64}$/;
/** 默认规则编码：8 位时间哈希（当前时间的 FNV-1a 32 位哈希，大写十六进制） */
function timeCode() {
  const text = `${Date.now()}-${performance.now()}`;
  let h = 0x811c9dc5;
  for (let i = 0; i < text.length; i++) {
    h ^= text.charCodeAt(i);
    h = Math.imul(h, 0x01000193) >>> 0;
  }
  return h.toString(16).toUpperCase().padStart(8, "0");
}
const { offset } = useTime();

/** 常用格式（顺序即按钮顺序） */
const TPL_KEYS = Object.keys(TEMPLATES) as (keyof typeof TEMPLATES)[];
/** 组件库分组（流水必须且只有一个，不在组件库里） */
const GROUPS = [
  { key: "FIX", kinds: ["TEXT", "SEP"] },
  { key: "DOC", kinds: ["PI", "BILL", "DATE"] },
  { key: "AUTO", kinds: ["INC"] },
  { key: "LINE", kinds: ["ATTACH", "LEN", "UNIT"] },
];
const LEGEND = ["FIX", "INC", "SEQ", "LINE"];

const mode = ref<"LIBRARY" | "CUSTOM">("LIBRARY");
const kw = ref("");
const picked = ref<any>(null);
/** 从规则库点选、填进「自定义」的规则（选项，见 rules.options）；没点选为 null */
const fromRule = ref<any>(null);
/** 规则编码（自定义规则存入规则库时用）：打开时带出登记时填的，没有为 8 位时间哈希 */
const ruleCode = ref("");
/** 识别码适用客户（页面上的清单）与改选的已释放号段（值；null = 取下一个值） */
const incCustomers = ref<string[]>([]);
const incPick = ref<number | null>(null);
/** 本 PI 的客户（适用客户须含它，不能删） */
const piCustomer = computed(() => props.lines[0]?.customer_code ?? "");
const custFound = ref<string[]>([]);
const custSearching = ref(false);
const custOptions = computed(() => Array.from(new Set([...incCustomers.value, ...custFound.value])));
async function searchCust(q: string) {
  custSearching.value = true;
  try {
    custFound.value = (await api.orderCustomers(q || undefined)) as string[];
  } finally {
    custSearching.value = false;
  }
}
/** 本 PI 的客户不能删：删掉时补回 */
watch(incCustomers, (v) => {
  if (piCustomer.value && !v.includes(piCustomer.value)) incCustomers.value = [piCustomer.value, ...v];
});
const hasInc = computed(() => built.value.spec.inc_end != null);
/** 已生效的适用客户（前缀已有规则时；见 preview 的 inc.current） */
const incCurrent = computed(() => incPreview.value?.current ?? null);
const sortedJoin = (xs?: string[] | null) => [...(xs ?? [])].sort().join(",");
/** 与已生效的清单不同：本 PI 生成成功后才生效 */
const custPending = computed(() => hasInc.value && !!incCurrent.value && sortedJoin(incCurrent.value) !== sortedJoin(incCustomers.value));
const incFree = computed(() => incPreview.value?.free ?? []);
const parts = ref<Part[]>([]);
/** 组件库「添加到」：前缀 / 后缀 */
const target = ref<"PRE" | "SUF">("PRE");
/** 悬停的清单行（示例上同一组件高亮） */
const hot = ref<number | null>(null);
/** 示例：最小号、最大号；上限自动突破时 max 为规则位数的最大号，brk 为突破后的第一个号 */
const sample = reactive<{ min: Sample | null; max: Sample | null; brk: Sample | null; error: string }>({
  min: null, max: null, brk: null, error: "",
});
const busy = ref("");
/** 识别码的预显示（随示例号一起从后台取） */
const incPreview = ref<IncPreview | null>(null);
/** 重号风险（2026-12-15）：与别的普通前缀互为开头、可能编出相同号时的提示文字（不拦，生成时逐号查重） */
const risks = ref<string[]>([]);
/** 流水容量提示（2026-12-16 同一前缀下各格式共用计数器：前缀最大号已到本格式的上限；不拦） */
const capacity = ref("");
/** 识别码取不到值的原因（已用完须改前缀、前缀已锁定别的客户等），按当前语言 */
const incErrorText = (e: IncPreview["error"]) => (e ? translateApiError({ code: e.code, params: e.params ?? {} }, e.message) : "");

/** 组件取值用的上下文：PI、点选的第一个单据编号（lines 按点选顺序，行内按钮为本行）；识别码取后台预显示的值 */
const partCtx = computed(() => ({
  pi: props.pi,
  billNo: props.lines[0]?.bill_no ?? "",
  incText: incPreview.value?.text ?? undefined,
}));
/** 组件换算成的自定义规则字段与校验错误 */
const built = computed(() => toSpec(parts.value, partCtx.value));
const errorText = computed(() => {
  const e = built.value.errors[0];
  return e ? t(`generate.rule.err.${e.code}`, e) : attachLockError.value;
});
const today = () => todayIn(offset.value);
const tplOn = computed(() => {
  const cur = partsSig(parts.value);
  return TPL_KEYS.find((k) => partsSig(TEMPLATES[k](today())) === cur) ?? "";
});

/** 流水文本（与后台 encoding.encode_seq 相同：流水组件的字符表，空为该进制默认字符表；上限自动突破时装不下按实际位数） */
const seqText = (n: number, base: number, len: number, grow = false, charset = "") => seqTextOf(n, base, len, charsetOf(base, charset), grow);
/** 本 PI 还要用到的最大流水：need 不留余量（位数不够的提示用），needDefault 留余量（定默认位数用） */
const need = computed(() => seqNeed(props.nextSeq, props.piQuota, 1));
const needDefault = computed(() => seqNeed(props.nextSeq, props.piQuota));
/** 新的流水组件：上限自动突破默认开启，位数默认 4 位（用完自动加位）；
 *  关闭时（原逻辑）位数按本 PI 订单数量取装得下的最少位数（不少于 4 位，订单数量小时与原来相同） */
const autoLen = (base: number, grow: boolean) => (grow ? SEQ_LEN_DEFAULT : seqLenFor(base, needDefault.value));
const autoSeq = (base = 10, grow = true): Part => ({ ...newPart("SEQ"), base, grow, len: autoLen(base, grow) });
/** 当前进制、位数下的最大流水（起始号上限）；上限自动突破时为加到 12 位的最大流水 */
const maxSeq = (p: SeqCfg) => maxSeqOf(p.base, p.len, p.grow);
/** 组件的取值：保存时定值的组件取值；流水取第一个号；米数、单位取第一个物料行的 */
function chipValue(p: Part) {
  const v = partValue(p, partCtx.value);
  if (v !== null) return v;
  const l = props.lines[0];
  if (p.kind === "SEQ") {
    const st = Number(p.start);
    return seqText(Number.isSafeInteger(st) && st > startMin.value ? st : startMin.value, Number(p.base) || 10, Number(p.len) || 4, !!p.grow, p.charset);
  }
  if (p.kind === "LEN") return p.pad ? (l?.length ?? "").padStart(p.pad, "0") : l?.length ?? "";
  if (p.kind === "ATTACH") return attachText(p, l?.attach_no);
  return l?.unit ?? "";
}
const chipType = (k: string) =>
  k === "SEQ" ? "SEQ" : k === "ATTACH" || k === "LEN" || k === "UNIT" ? "LINE" : k === "SEP" ? "SEP" : k === "INC" ? "INC" : "FIX";

/** 流水的位置；没有流水时（不应出现）全部算前缀 */
const seqAt = computed(() => {
  const i = parts.value.findIndex((p) => p.kind === "SEQ");
  return i < 0 ? parts.value.length : i;
});
/** 附件项次的位置（在流水之前才算；没有为 -1）：它和它与流水之间的固定字符单独成段，不算前缀 */
const attAt = computed(() => {
  const i = parts.value.findIndex((p) => p.kind === "ATTACH");
  return i >= 0 && i < seqAt.value ? i : -1;
});
const secOf = (i: number): SecKey =>
  i < seqAt.value ? (attAt.value >= 0 && i >= attAt.value ? "ATT" : "PRE") : i === seqAt.value ? "SEQ" : "SUF";
/** 组件清单的分段（i 为在整条组成里的下标，序号 = i + 1）；没有附件项次时没有 ATT 段 */
const sections = computed(() =>
  (["PRE", "ATT", "SEQ", "SUF"] as SecKey[]).filter((k) => k !== "ATT" || attAt.value >= 0).map((key) => {
    const rows = parts.value.map((p, i) => ({ p, i })).filter((r) => secOf(r.i) === key);
    return { key, rows, text: rows.map((r) => chipValue(r.p)).join("") };
  }),
);
/** 示例上排：有取值的组件按三段分组 */
const bigGroups = computed(() =>
  sections.value
    .map((s) => ({
      key: s.key,
      segs: s.rows.map(({ p, i }) => ({ id: p.id, no: i + 1, text: chipValue(p), type: chipType(p.kind) })).filter((g) => g.text),
    }))
    .filter((g) => g.segs.length),
);

const reasonText = (code: string) =>
  t(code === "TAKEN" ? "generate.rule.taken" : `generate.rule.err.${code}`, { max: code === "SEP_TOO_LONG" ? SEP_MAX : PREFIX_MAX });
/** 组件库各组件按「添加到」放不下的原因（空为放得下） */
const addBlock = computed<Record<string, string>>(() =>
  Object.fromEntries(GROUPS.flatMap((g) => g.kinds).map((k) => [
    k, blockReason(parts.value, k, addIndex(parts.value, k, target.value, partCtx.value), partCtx.value),
  ])),
);
function setParts(ps: Part[]) {
  parts.value = ps;
}
/** 提示里带「撤销」 */
function undoable(text: string, undo: () => void) {
  const m = ElMessage({
    type: "success",
    duration: 5000,
    message: h("span", [text, " ", h("a", { class: "undo", onClick: () => { undo(); m.close(); } }, t("generate.rule.undo"))]),
  });
}
function applyTpl(k: keyof typeof TEMPLATES) {
  const prev = parts.value;
  setParts(TEMPLATES[k](today()) as Part[]);
  undoable(t("generate.rule.tplApplied", { name: t(`generate.rule.tpl.${k}`) }), () => setParts(prev));
}
function addPart(kind: string) {
  if (addBlock.value[kind]) return;
  const p: Part = newPart(kind, today());
  // 附件项次：连接符默认 -（所选单据已按这个前缀出号时按号上的连接符；否则本 PI 用过这个前缀、带附件项次时按它用过的）
  const af = attachFmt.value?.with_attach ? attachFmt.value : prefixFmt.value;
  if (kind === "ATTACH" && af?.with_attach) Object.assign(p, { head: af.attach_head ?? "", tail: af.attach_tail ?? "" });
  setParts(insertAt(parts.value, addIndex(parts.value, kind, target.value, partCtx.value), p));
}
/** 上移 / 下移第 i 个组件（d = -1 / 1）：越过流水即在前缀、后缀之间换段；放不下时按钮置灰 */
const moveTarget = (i: number, d: number) => (d < 0 ? i - 1 : i + 2);
function canMove(i: number, d: number) {
  const to = moveTarget(i, d);
  if (to < 0 || to > parts.value.length) return false;
  return !newErrors(parts.value, moveTo(parts.value, i, to), partCtx.value).length;
}
function moveRow(i: number, d: number) {
  if (canMove(i, d)) setParts(moveTo(parts.value, i, moveTarget(i, d)));
}
function removeRow(i: number) {
  const prev = parts.value, p = prev[i];
  if (!p || p.kind === "SEQ") return;
  hot.value = null;
  setParts(prev.filter((_, j) => j !== i));
  undoable(t("generate.rule.partRemoved", { name: t(`generate.rule.part.${p.kind}`) }), () => setParts(prev));
}
/** 示例行：最小号、最大号；上限自动突破时为最小号、规则位数的最大号、突破后的第一个号 */
const sampleRows = computed(() =>
  (sample.brk
    ? [["sampleMin", sample.min], ["sampleTop", sample.max], ["sampleBrk", sample.brk]]
    : [["sampleMin", sample.min], ["sampleMax", sample.max]]
  ).filter((r) => r[1]) as [string, Sample][],
);

/** 默认前缀组件：本 PI 已生成的号还在时沿用已用的前缀（之后各张单据都用它，流水接续）；否则取点选的第一个单据编码后 7 位，
 *  取不到时用 PI 第一张单据的（同 genScope.defaultRulePrefix）。生成时后台查前缀全局唯一。 */
function defaultHead(): Part[] {
  if (props.rulePrefix?.custom) return [textPart(props.rulePrefix.prefix)];
  // 第二 SN 没有默认前缀（取单据编码时与第一 SN 的前缀相同），须手动填写
  if (props.slot === 2) return [textPart(props.rulePrefix?.prefix ?? "")];
  if ((props.lines[0]?.bill_no ?? "").slice(-7)) return [newPart("BILL")];
  return [textPart(props.rulePrefix?.prefix ?? "")];
}
/** 前缀已归属本 PI 时锁定的格式（进制、流水位数不能改） */
const lockedOf = (prefix: string): CustomRule | null => props.prefixLocked?.[prefix] ?? null;
/** 默认组成：默认前缀 + 流水（上限自动突破默认开启、4 位；本 PI 已用前缀时按已用的格式；默认前缀已归属本 PI 时
 *  （号已全部删掉）按它锁定的格式），不带米数、不带单位 */
function defaultParts(grow = true): Part[] {
  const head = defaultHead();
  const used = props.rulePrefix?.custom ?? lockedOf(toSpec([...head, newPart("SEQ")], partCtx.value).spec.prefix);
  return used ? fromSpec({ ...used, seq_start: null, seq_grow: grow }, head) : [...head, autoSeq(10, grow)];
}
function resetParts() {
  const prev = parts.value;
  setParts(defaultParts());
  undoable(t("generate.rule.resetDone"), () => setParts(prev));
}

const filtered = computed(() => {
  const k = kw.value.trim().toLowerCase();
  if (!k) return props.options;
  return props.options.filter((o) => `${o.rule_code} ${o.rule_name} ${o.category_value}`.toLowerCase().includes(k));
});
/** 当前前缀用过的格式（已归属本 PI）：只作附件项次连接符的默认值（2026-12-16 变更（六）起附件项次段按单据锁定，见 attachFmt） */
const prefixFmt = computed(() => lockedOf(built.value.spec.prefix));
/** 所选单据有号、号上的前缀正是当前前缀时锁定的流水格式（2026-12-16 按单据锁定：进制、流水位数、字符表置灰）；
 *  没有号的单据可以用同一前缀下别的流水格式（共用流水计数器，可能重号时提示） */
const lockedBill = computed(() => {
  const prefix = built.value.spec.prefix;
  for (const l of props.lines) {
    const f = props.billFormats?.[l.bill_no];
    if (f && f.prefix === prefix) return { bill: l.bill_no, ...f };
  }
  return null;
});
const locked = computed(() => lockedBill.value);
/** 附件项次段按单据锁定（2026-12-16 变更（六））：所选单据有号、号上的前缀正是当前前缀时，带不带附件项次、前后连接符
 *  须与号上的相同（同一前缀下别的单据、别的 PI 可以不同，可能重号时提示风险、生成时逐号查重） */
const attachFmt = computed(() => lockedBill.value);
const lockTitle = computed(() => {
  const b = lockedBill.value;
  return b
    ? t("generate.rule.billFmtLocked", { bill: b.bill, prefix: b.prefix, format: fmtText(b, t) })
    : undefined;
});
/** 后连接符不填（或以数字、小数点开头）：项次与流水分不开，可能重号（只提示，保存时再确认一次） */
const attachDup = computed(() => attachWarn(built.value.spec));
/** 自动突破开启、流水后紧跟的字符可能出现在流水里：加位前后可能重号（只提示，保存时再确认一次） */
const growDup = computed(() => growWarn(built.value.spec, charsetOf(built.value.spec.base, built.value.spec.charset)));
/** 所选单据已按当前前缀出号时附件项次段锁定（带不带、连接符与号上的相同）：不同时的提示，并且不能保存 */
const attachLockTitle = computed(() => (attachFmt.value ? attachLockError.value || undefined : undefined));
const attachLockError = computed(() => {
  const lk = attachFmt.value;
  if (!lk) return "";
  const s = built.value.spec;
  const w = !!s.with_attach, lw = !!lk.with_attach;
  if (w === lw && (!w || ((s.attach_head || "") === (lk.attach_head || "") && (s.attach_tail || "") === (lk.attach_tail || "")))) return "";
  const used = lw ? t("generate.rule.attachUsed", { head: lk.attach_head || "", tail: lk.attach_tail || "" }) : t("generate.rule.attachNone");
  return t("generate.rule.billAttachLocked", { bill: lk.bill, prefix: lk.prefix, used });
});
/** 本 PI 已用这个前缀（同格式沿用那一版、流水接续）：起始号下限为接续的下一个号，可改大往后跳。 */
const prefixUsed = computed(() => !!props.rulePrefix?.custom && built.value.spec.prefix === props.rulePrefix.prefix);
/** 前缀已登记（本 PI 登记的前缀）：自动突破按前缀统一设置，在规则库改 */
const growLocked = computed(() => !!props.rulePrefix?.registered && built.value.spec.prefix === props.rulePrefix.prefix);
/** 起始号下限：已用前缀为接续的下一个号，否则为 1 */
const startMin = computed(() => (prefixUsed.value ? Math.max(Number(props.nextSeq) || 1, 1) : 1));
/** 提交用的起始号：大于下限才提交（等于下限即接续 / 从 1 起，按未指定，请求体与原来相同） */
const seqStart = () => {
  const s = built.value.spec.seq_start;
  return s && s > startMin.value ? s : null;
};
const anyGenerated = computed(() => props.lines.some((l) => l.generated_qty > 0));
/** 编码格式的比较项（流水上限自动突破按前缀，起始号只管下一次生成，都不算） */
const CFG_KEYS = ["prefix", "base", "seq_len", "charset", "with_length", "length_pad", "sep_before", "sep_after", "with_unit", "suffix",
  "inc_start", "inc_end", "inc_tail", "inc_customers", "inc_pick", "with_attach", "attach_head", "attach_tail"] as const;
const cfgOf = (c: any) => CFG_KEYS.map((k) => {
  const v = c?.[k];
  if (k === "with_length" || k === "with_unit") return !!v;
  // 字符表：没有、空与该进制默认字符表相同
  if (k === "charset") return normCharset(c?.base, v);
  if (k === "with_attach") return !!v;
  if (k === "attach_head" || k === "attach_tail") return c?.with_attach ? v || "" : "";
  if (k === "length_pad") return c?.with_length ? Number(v) || 0 : 0;
  if ((k === "sep_before" || k === "sep_after")) return c?.with_length ? v || "" : "";
  if (k === "inc_start" || k === "inc_end" || k === "inc_pick") return v == null ? null : Number(v);
  if (k === "inc_customers") return c?.inc_end == null ? "" : sortedJoin(v);
  return v ?? "";
});
/** 页面上的完整配置（编码格式 + 识别码适用客户、改选的号段） */
const fullSpec = computed(() => (hasInc.value
  ? { ...built.value.spec, inc_customers: incCustomers.value, inc_pick: incPick.value }
  : built.value.spec));
const sameCfg = (a: any, b: any) => JSON.stringify(cfgOf(a)) === JSON.stringify(cfgOf(b));
/** 点选的规则没改过（起始号也没填）：按规则库规则登记（rule_id），与原来在规则库页签选用相同 */
const unchanged = computed(() => !!fromRule.value?.custom && sameCfg(fullSpec.value, fromRule.value.custom) && !seqStart());
/** 前缀的规则（一个前缀一条规则；带识别码的按前缀层文本） */
const ruleOfPrefix = computed(() => props.options.find((o) => o.prefix === built.value.spec.prefix) ?? null);
/** 确定后的结果：USE 用这条规则 / ATTACH 归到前缀的规则下为本 PI 另出版本 / NEW 新前缀，生成后存为新规则 */
const outcome = computed(() => {
  if (mode.value !== "CUSTOM" || built.value.errors.length || !built.value.spec.prefix) return null;
  if (unchanged.value) return { kind: "USE", code: fromRule.value.rule_code };
  const r = ruleOfPrefix.value;
  if (r && r.custom && sameCfg(fullSpec.value, r.custom)) return { kind: "USE", code: r.rule_code };
  if (r) return { kind: "ATTACH", code: r.rule_code, prefix: built.value.spec.prefix };
  return { kind: "NEW", prefix: built.value.spec.prefix };
});
/** 规则编码可改：前缀是新的（生成成功后新建规则）；前缀已有规则时用那条规则的编码 */
const codeEditable = computed(() => !outcome.value || outcome.value.kind === "NEW");
/** 规则编码格式（同后台 RULE_CODE_INVALID）；留空按时间哈希，不校验是否与已有编码相同 */
const codeError = computed(() =>
  codeEditable.value && ruleCode.value && !RULE_CODE_RE.test(ruleCode.value)
    ? translateApiError({ code: "RULE_CODE_INVALID", params: {} }, "")
    : "",
);
const canSave = computed(() => {
  if (!props.lines.length || mode.value !== "CUSTOM") return false;
  if (unchanged.value) return !fromRule.value.inc_error;
  return !built.value.errors.length && !!built.value.spec.prefix && !sample.error && !codeError.value && !attachLockError.value;
});

/** 打开即在自定义页签：前缀为默认前缀；其他组件按本 PI 已用这个前缀的格式（保存时沿用那一版），
 *  没有时按所选物料行现有的自定义规则拆回组件，再没有用默认（流水 4 位）。 */
function onOpen() {
  kw.value = "";
  fromRule.value = null;
  sample.error = "";
  sample.min = null;
  sample.max = null;
  sample.brk = null;
  incPreview.value = null;
  const cur = props.lines.length === 1 ? (props.slot === 2 ? props.lines[0].rule2 : props.lines[0].rule) : null;
  const base = props.rulePrefix?.custom ?? (cur?.mode === "CUSTOM" ? cur.custom : null);
  // 起始号带出所选物料行已存的：新前缀的自定义规则，或沿用本 PI 已用前缀时另记的（还没生成过）
  const own = props.rulePrefix?.custom ? cur?.prefix === props.rulePrefix.prefix : cur?.mode === "CUSTOM";
  const start = own ? cur?.seq_start ?? null : null;
  ruleCode.value = props.rulePrefix?.rule_code || (own && cur?.mode === "CUSTOM" ? cur?.custom?.rule_code : "") || timeCode();
  // 上限自动突破按前缀：本 PI 已登记时为前缀的开关，否则默认开启
  const grow = props.rulePrefix?.registered ? props.rulePrefix.seq_grow ?? true : own ? cur?.seq_grow ?? true : true;
  parts.value = base ? fromSpec({ ...base, seq_start: start, seq_grow: grow }, defaultHead()) : defaultParts(grow);
  setIncState(base);
  target.value = "PRE";
  hot.value = null;
  mode.value = "CUSTOM";
  picked.value = cur?.rule_id ? props.options.find((o) => o.rule_id === cur.rule_id) ?? null : null;
  schedule();
}

/** 点选规则（即选前缀）：按本 PI 用它时的配置填进「自定义」并切过去，在那里改；不改直接确定即用这条规则 */
function pick(o: any) {
  picked.value = o;
  if (!o.custom) return;
  const prev = parts.value;
  const grow = props.rulePrefix?.registered && props.rulePrefix.prefix === o.prefix ? props.rulePrefix.seq_grow ?? true : true;
  const prevInc = [incCustomers.value, incPick.value] as const;
  fromRule.value = o;
  parts.value = fromSpec({ ...o.custom, seq_start: null, seq_grow: grow }, [textPart(o.custom.prefix)]);
  setIncState(o.custom);
  mode.value = "CUSTOM";
  schedule();
  undoable(t("generate.rule.pickedFill", { code: o.rule_code }), () => {
    parts.value = prev;
    fromRule.value = null;
    [incCustomers.value, incPick.value] = [...prevInc];
  });
}
/** 识别码适用客户、改选号段按配置带出（没有时为本 PI 的客户） */
function setIncState(c: any) {
  const xs: string[] = c?.inc_customers ?? [];
  incCustomers.value = xs.length ? [...xs] : piCustomer.value ? [piCustomer.value] : [];
  incPick.value = c?.inc_pick ?? null;
  custFound.value = [];
}

let timer: ReturnType<typeof setTimeout> | undefined;
function schedule() {
  clearTimeout(timer);
  timer = setTimeout(previewCustom, 300);
}
watch(parts, () => mode.value === "CUSTOM" && schedule(), { deep: true });
watch([incCustomers, incPick], () => mode.value === "CUSTOM" && hasInc.value && schedule());

/** 流水组件（行上只显示结果，进制、位数、自动突破、起始号、字符表在「修改」浮窗里改） */
const seqPart = computed(() => parts.value.find((p) => p.kind === "SEQ"));
/** 所选单据有号、前缀改成（或套用常用格式后成为）号上的前缀：进制、流水位数、字符表改为号上的格式（按单据锁定） */
watch(
  () => [locked.value, seqPart.value?.id] as const,
  ([lk]) => {
    const p = seqPart.value;
    if (!lk || !p) return;
    if (p.base !== lk.base) p.base = lk.base;
    if (p.len !== lk.seq_len) p.len = lk.seq_len;
    // 字符表同样锁定（空 = 默认字符表）
    const cs = normCharset(lk.base, lk.charset);
    if ((p.charset ?? "") !== cs) p.charset = cs;
  },
);
/** 所选单据已按当前前缀出号：附件项次的连接符按单据锁定（组成里有附件项次组件时改为号上的连接符；带不带不自动改，
 *  不一致时提示） */
watch(
  () => [attachFmt.value, parts.value.find((x) => x.kind === "ATTACH")?.id] as const,
  ([lk]) => {
    const a = parts.value.find((x) => x.kind === "ATTACH");
    if (a && lk?.with_attach) {
      if (a.head !== (lk.attach_head ?? "")) a.head = lk.attach_head ?? "";
      if (a.tail !== (lk.attach_tail ?? "")) a.tail = lk.attach_tail ?? "";
    }
  },
);
/** 流水设置浮窗：sd 为暂存的设置（打开时从流水组件取），点「确认」才写回组件 */
const sdOpen = ref(false);
const sd = reactive({ base: 10, len: 4, grow: true, start: null as number | null, charset: "" });
function sdLoad(p: Part) {
  Object.assign(sd, { base: Number(p.base) || 10, len: Number(p.len) || 4, grow: !!p.grow, start: p.start ?? null, charset: p.charset ?? "" });
}
/** 改进制：位数还是上一个进制按订单数量给的默认值（没手动改过）就跟着换成新进制的默认值；字符表回到新进制的默认字符表。
 *  本 PI 已用的前缀格式锁定（浮窗里置灰），不会走到这里 */
function sdBase(v: any) {
  const b = Number(v), old = sd.base;
  if (b === old) return;
  sd.base = b;
  if (!prefixUsed.value && !sd.grow && sd.len === seqLenFor(old, needDefault.value)) sd.len = seqLenFor(b, needDefault.value);
  sd.charset = "";
}
/** 开关上限自动突破：位数还是默认值（没手动改过）就换成另一种的默认值（开启 4 位，关闭按订单数量）；本 PI 已用的前缀格式不动 */
function sdGrow(v: any) {
  const g = !!v, old = sd.grow;
  if (g === old) return;
  sd.grow = g;
  if (!prefixUsed.value && !locked.value && sd.len === autoLen(sd.base, old)) sd.len = autoLen(sd.base, g);
}
const sdCsErr = computed(() => charsetError(sd.base, sd.charset));
/** 浮窗里的流水示例：起始号 ～ 本位数最大号；开启自动突破时另带突破后的第一个号 */
const sdSample = computed(() => {
  const cs = charsetOf(sd.base, sdCsErr.value ? "" : sd.charset);
  const top = maxSeqOf(sd.base, sd.len);
  const st = Math.min(sd.start ?? startMin.value, sd.grow ? Number.MAX_SAFE_INTEGER : top);
  return {
    min: seqTextOf(st, sd.base, sd.len, cs, sd.grow),
    max: seqTextOf(Math.max(top, st), sd.base, sd.len, cs, sd.grow),
    brk: sd.grow && sd.len < SEQ_LEN_MAX ? seqTextOf(Math.max(top, st) + 1, sd.base, sd.len, cs, true) : "",
  };
});
/** 浮窗里按暂存的设置提示自动突破可能重号 */
const sdGrowDup = computed(() => growWarn({ ...built.value.spec, seq_grow: sd.grow }, charsetOf(sd.base, sd.charset)));
function sdSave(p: Part) {
  if (sdCsErr.value) return;
  Object.assign(p, { base: sd.base, len: sd.len, grow: sd.grow, start: sd.start, charset: normCharset(sd.base, sd.charset) });
  sdOpen.value = false;
}
/** 位数不够装下本 PI 还要的流水（不含余量）：提示改大位数或换进制 */
const seqShort = (p: SeqCfg) => !p.grow && !prefixUsed.value && !locked.value && maxSeq(p) < need.value;

async function previewCustom() {
  sample.min = null;
  sample.max = null;
  sample.brk = null;
  sample.error = "";
  risks.value = [];
  capacity.value = "";
  const { spec, errors } = built.value;
  if (errors.length || !spec.prefix || attachLockError.value) return;
  try {
    const l = props.lines[0];
    // 后台返回从起始号起的前 5 个号与最大号：取第一个为最小、最后一个为最大
    const r = await api.previewRule({
      // 示例从实际的第一个号起：填了起始号按它，已用前缀没填按接续的下一个号
      ...spec, seq_start: seqStart() ?? (startMin.value > 1 ? startMin.value : undefined), length: l?.length || undefined, unit: l?.unit || undefined,
      // 附件项次：示例按第一个物料行的（比位数长时后台用示例值 1）
      attach: l?.attach_no || undefined,
      // 带识别码：按本 PI 将取的值出示例（后台按客户编码下的 PI 取，只预显示）
      // pi_no：重号风险不算已腾空只归本 PI 的前缀（2026-12-15 起一直带）
      pi_no: props.pi,
      ...(spec.inc_end != null ? { inc_customers: incCustomers.value, inc_pick: incPick.value } : {}),
    });
    incPreview.value = r.inc ?? null;
    risks.value = riskLines(r.risks, t);
    capacity.value = capacityLine(r.capacity, t);
    if (r.inc?.error) sample.error = incErrorText(r.inc.error);
    const list: any[] = r.samples ?? [];
    const len = spec.length_pad ? String(r.sample_length ?? "").padStart(spec.length_pad, "0") : String(r.sample_length ?? "");
    const att = r.sample_attach != null ? String(r.sample_attach) : "";
    const toSample = (x: any): Sample | null =>
      x ? { sn: x.sn, segs: sampleSegments(parts.value, partCtx.value, x.sn, x.seq_text, len, r.sample_unit ?? "", att) } : null;
    sample.min = toSample(list[0]);
    // 上限自动突破：后台在规则位数的最大号之后另带突破后的第一个号（最大流水 + 1）
    const top = Number(r.max_seq);
    const brk = spec.seq_grow ? list.find((x) => Number(x.seq_dec) === top + 1) : undefined;
    sample.max = toSample(brk ? list.find((x) => Number(x.seq_dec) === top) : list[list.length - 1]);
    sample.brk = toSample(brk);
  } catch (e) {
    sample.error = e instanceof ApiError ? e.message : String(e);
  }
}

const refs = () => props.lines.map((l) => ({ bill_no: l.bill_no, seq: l.seq }));

async function confirmChange() {
  if (!anyGenerated.value) return true;
  try {
    await ElMessageBox.confirm(t("generate.rule.changeConfirm"), t("generate.rule.dialogTitle"), { type: "warning" });
    return true;
  } catch {
    return false;
  }
}

/** 前缀已有规则、这次删了适用客户：先列出受影响的 PI（本 PI 生成成功后才执行），确认后才保存 */
async function confirmCustRemoval() {
  const cur = incCurrent.value;
  const r = ruleOfPrefix.value;
  if (unchanged.value || !hasInc.value || !cur || !r) return true;
  if (!cur.some((c) => !incCustomers.value.includes(c))) return true;
  const res: any = await api.incCustomersImpact(r.rule_id, { customers: incCustomers.value, pi_no: props.pi });
  if (!res?.impact?.length) return true;
  const text = res.impact
    .map((x: any) => `${x.pi_no}（${x.customer}）：${x.actions.map((a: string) => t(`rules.incImpact.${a}`)).join("、")}`)
    .join("\n");
  try {
    await ElMessageBox.confirm(text, t("generate.rule.incImpactTitle"), { type: "warning", customStyle: { whiteSpace: "pre-line" } });
    return true;
  } catch {
    return false;
  }
}
/** 后连接符不填时保存前再提示一次可能重号（用户确认后照常保存） */
async function confirmAttachDup() {
  if (unchanged.value || !attachDup.value) return true;
  try {
    await ElMessageBox.confirm(t("generate.rule.attachNoSepConfirm"), t("generate.rule.dialogTitle"), { type: "warning" });
    return true;
  } catch {
    return false;
  }
}
/** 自动突破开启、流水后没有分隔时保存前再提示一次可能重号（用户确认后照常保存） */
async function confirmGrowDup() {
  if (unchanged.value || !growDup.value) return true;
  try {
    await ElMessageBox.confirm(t("generate.rule.growNoSepConfirm"), t("generate.rule.dialogTitle"), { type: "warning" });
    return true;
  } catch {
    return false;
  }
}
async function save() {
  if (!(await confirmChange())) return;
  if (!(await confirmCustRemoval())) return;
  if (!(await confirmAttachDup())) return;
  if (!(await confirmGrowDup())) return;
  busy.value = "save";
  try {
    const body: Record<string, unknown> = { pi_no: props.pi, lines: refs(), ...(props.slot === 2 ? { slot: 2 } : {}) };
    if (unchanged.value) {
      // 点选的规则没改：按规则库规则登记（别的 PI 已用时共用前缀）
      body.rule_id = fromRule.value.rule_id;
    } else {
      // 请求体：prefix、base、seq_len、with_length、length_pad、sep_before、sep_after、with_unit、suffix、seq_start，
      // 另带 seq_grow（上限自动突破，后台不传按关闭）；带附件项次时另带 with_attach、attach_head、attach_tail
      // rule_code：新前缀时带上（生成成功后按它存入规则库；留空后台按时间哈希）
      body.custom = { ...fullSpec.value, seq_start: seqStart(), ...(outcome.value?.kind === "NEW" && ruleCode.value ? { rule_code: ruleCode.value } : {}) };
    }
    // 按单据选规则：后台按所选物料行所在的整张单据保存（勾选了本 PI 全部单据时同时改 PI 默认规则），返回作用的物料行数
    const r: any = await api.selectLineRule(body);
    ElMessage.success(t("generate.rule.savedPi", { n: r?.lines ?? props.lines.length }));
    // 重号风险：保存成功（不拦），另提示一次
    const rl = riskLines(r?.risks, t);
    if (rl.length) ElMessage.warning({ message: `${t("dupSn.riskTitle")}：${rl.join("；")}`, duration: 10000, showClose: true });
    const cap = capacityLine(r?.capacity, t);
    if (cap) ElMessage.warning({ message: cap, duration: 10000, showClose: true });
    if (r?.rule?.inc?.prefix) ElMessage.info(t("generate.rule.savedInc", { prefix: r.rule.inc.prefix }));
    emit("saved");
    emit("update:modelValue", false);
  } finally {
    busy.value = "";
  }
}

/** 所选单据改用本 PI 的默认规则（清掉单据规则；单据有号时默认规则的前缀须与号上的相同，后台校验）。 */
async function useDefault() {
  busy.value = "default";
  try {
    const r: any = await api.selectLineRule({
      pi_no: props.pi, lines: refs(), use_default: true, ...(props.slot === 2 ? { slot: 2 } : {}),
    });
    ElMessage.success(t("generate.rule.savedPi", { n: r?.lines ?? props.lines.length }));
    emit("saved");
    emit("update:modelValue", false);
  } finally {
    busy.value = "";
  }
}
</script>

<style scoped>
.mb { margin-bottom: 12px; }
.outcome { display: flex; gap: 8px; align-items: center; font-size: 12px; }
.mt { margin-top: 12px; }
.w80 { width: 80px; }
.w100 { width: 100px; }
.w140 { width: 140px; }
.tip { margin-left: -6px; color: var(--el-text-color-secondary); cursor: help; }
.w180 { width: 180px; }
.w200 { width: 200px; }
.w260 { width: 260px; }
.top { display: flex; justify-content: space-between; align-items: center; gap: 12px; margin-bottom: 12px; flex-wrap: wrap; }
.lb { font-size: 12px; color: var(--el-text-color-regular); }
.muted { color: var(--app-muted); }
.err { color: var(--el-color-danger); font-size: 12px; }
/* 着色：保存时定值 / 流水 / 按物料行取值（分隔符同定值，虚线） */
.legend { display: flex; gap: 12px; align-items: center; font-size: 12px; color: var(--el-text-color-regular); }
.legend > span { display: inline-flex; align-items: center; gap: 4px; }
.sw { width: 12px; height: 12px; border-radius: 3px; display: inline-block; border: 1px solid var(--el-border-color-darker); background: var(--el-fill-color); }
.sw.c-SEQ { background: var(--el-color-primary-light-9); border-color: var(--el-color-primary); }
.sw.c-LINE { background: var(--el-color-warning-light-9); border-color: var(--el-color-warning); }
.sw.c-INC { background: var(--el-color-success-light-9); border-color: var(--el-color-success); }
/* 规则库 */
.rule-list { border: 1px solid var(--el-border-color-lighter); border-radius: 8px; max-height: 360px; overflow: auto; }
.rule-list .it { display: grid; grid-template-columns: 16px minmax(0, 1.1fr) minmax(0, 0.9fr) 72px minmax(0, 0.7fr) minmax(0, 1.5fr) minmax(0, 1.5fr) 200px; gap: 10px; align-items: center; padding: 8px 12px; cursor: pointer; border-bottom: 1px solid var(--el-border-color-lighter); outline: none; }
.rule-list .it:last-child { border-bottom: none; }
.rule-list .it:hover, .rule-list .it:focus-visible { background: var(--el-fill-color-light); }
.rule-list .it.hd:hover { background: var(--el-fill-color-lighter); }
.rule-list .it.on { background: var(--el-color-primary-light-9); }
.rule-list .radio { width: 14px; height: 14px; border-radius: 50%; border: 1.5px solid var(--el-border-color-darker); box-sizing: border-box; }
.rule-list .it.on .radio { border: 4px solid var(--el-color-primary); }
.rule-list .it.hd { position: sticky; top: 0; z-index: 1; cursor: default; padding-top: 6px; padding-bottom: 6px; font-size: 12px; color: var(--el-text-color-secondary); background: var(--el-fill-color-lighter); }
.rule-list .c { min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; font-size: 13px; }
.rule-list b.c { font-weight: 500; }
.rule-list .c.sample { color: var(--el-text-color-placeholder); }
.rule-list .tags { display: flex; gap: 6px; justify-content: flex-end; flex-wrap: wrap; }
.rule-list .empty { padding: 20px; text-align: center; color: var(--app-muted); }
.parts-box { display: flex; flex-direction: column; gap: 12px; }
/* 常用格式 */
.tpls { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
.tpl { font: inherit; font-size: 12px; cursor: pointer; border: 1px solid var(--el-border-color-lighter); background: var(--el-fill-color-light); color: var(--el-text-color-regular); border-radius: 12px; padding: 3px 10px; }
.tpl:hover { border-color: var(--el-color-primary-light-5); color: var(--el-color-primary); }
.tpl.on { border-color: var(--el-color-primary-light-5); background: var(--el-color-primary-light-9); color: var(--el-color-primary); }
/* 示例：上排按前缀 / 流水 / 后缀分组，下排最小 / 最大号 */
.prev { border: 1px solid var(--el-border-color); border-radius: 8px; background: var(--el-fill-color-lighter); padding: 12px 16px 10px; display: flex; flex-direction: column; gap: 10px; }
.big { display: flex; flex-wrap: wrap; align-items: flex-start; gap: 8px 6px; min-height: 64px; }
.grp { display: flex; flex-direction: column; gap: 4px; min-width: 0; max-width: 100%; }
.grp .segs { display: flex; flex-wrap: wrap; align-items: flex-end; }
.grp .br { height: 7px; border: 1.5px solid var(--el-text-color-secondary); border-top: none; border-radius: 0 0 5px 5px; margin: 0 1px; }
.grp .gt { font-size: 12px; color: var(--el-text-color-regular); text-align: center; font-weight: 600; }
.grp.g-SEQ .br { border-color: var(--el-color-primary); }
.grp.g-SEQ .gt { color: var(--el-color-primary); }
.grp.g-SUF .br { border-style: dashed; }
.grp.g-ATT .br { border-color: var(--el-color-warning); }
.grp.g-ATT .gt { color: var(--el-color-warning-dark-2); }
.bs { display: flex; flex-direction: column; align-items: center; gap: 2px; }
.bs .n { font-size: 10px; line-height: 1; color: var(--el-text-color-regular); }
.bs .v { font-size: 22px; line-height: 1.3; padding: 0 2px; border-radius: 3px; border-bottom: 3px solid transparent; white-space: nowrap; }
.bs.c-SEQ .v { color: var(--el-color-primary); background: var(--el-color-primary-light-9); }
.bs.c-LINE .v { color: var(--el-color-warning-dark-2); background: var(--el-color-warning-light-9); }
.bs.c-INC .v { color: var(--el-color-success-dark-2); background: var(--el-color-success-light-9); }
.bs.hot .v { border-bottom-color: var(--el-color-primary); background: var(--el-color-primary-light-8); }
.bs.hot .n { color: var(--el-color-primary); font-weight: 700; }
.sample { display: flex; flex-wrap: wrap; align-items: baseline; gap: 6px 14px; }
.sample .rng { display: inline-flex; align-items: baseline; gap: 6px; min-width: 0; }
.sample .sn { font-size: 14px; word-break: break-all; }
.sample .s-SEQ { color: var(--el-color-primary); background: var(--el-color-primary-light-9); border-radius: 2px; }
.sample .s-LINE { color: var(--el-color-warning-dark-2); background: var(--el-color-warning-light-9); border-radius: 2px; }
.sample .s-INC { color: var(--el-color-success-dark-2); background: var(--el-color-success-light-9); border-radius: 2px; }
/* 组件库 + 组件清单 */
.cols { display: flex; gap: 14px; align-items: flex-start; }
.lib { width: 160px; flex: none; border: 1px solid var(--el-border-color-lighter); border-radius: 8px; padding: 10px; display: flex; flex-direction: column; gap: 8px; }
.lib .gl { font-size: 12px; color: var(--el-text-color-regular); margin-top: 2px; }
.lib .tg { display: flex; }
.lib .tg :deep(.el-radio-button) { flex: 1; }
.lib .tg :deep(.el-radio-button__inner) { width: 100%; }
.lib .it { font: inherit; font-size: 13px; text-align: left; cursor: pointer; border: 1px solid var(--el-border-color); background: var(--el-bg-color); border-radius: 4px; padding: 5px 10px; color: var(--el-text-color-primary); display: flex; justify-content: space-between; align-items: center; gap: 4px; }
.lib .it:hover:not(:disabled) { border-color: var(--el-color-primary); background: var(--el-color-primary-light-9); color: var(--el-color-primary); }
.lib .it:disabled { background: var(--el-fill-color-light); color: var(--el-text-color-placeholder); cursor: not-allowed; }
.lib .it small { font-size: 11px; color: var(--el-text-color-regular); white-space: nowrap; }
.lib .it:disabled small { color: var(--el-text-color-placeholder); }
.list { flex: 1; min-width: 0; border: 1px solid var(--el-border-color-lighter); border-radius: 8px; overflow: hidden; }
.lh, .row { display: grid; grid-template-columns: 30px 80px minmax(0, 1fr) 112px 84px; align-items: center; gap: 8px; padding: 0 12px; }
.lh { height: 32px; background: var(--el-fill-color-light); font-size: 12px; color: var(--el-text-color-regular); border-bottom: 1px solid var(--el-border-color-lighter); }
.lh .r { text-align: right; }
.sh { display: flex; align-items: center; gap: 10px; padding: 6px 12px; border-bottom: 1px solid var(--el-border-color-lighter); background: var(--el-fill-color-lighter); min-width: 0; }
.sh b { font-size: 13px; font-weight: 600; white-space: nowrap; }
.sh .lb { white-space: nowrap; }
.sh .sv { font-size: 13px; background: var(--el-bg-color); border: 1px solid var(--el-border-color-lighter); border-radius: 3px; padding: 0 6px; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.sh .cnt { font-size: 12px; color: var(--el-text-color-regular); margin-left: auto; white-space: nowrap; }
.sh .cnt.bad { color: var(--el-color-danger); }
.sh.sh-SEQ { background: var(--el-color-primary-light-9); }
.sh.sh-SEQ b { color: var(--el-color-primary); }
.sh.sh-ATT { background: var(--el-color-warning-light-9); }
.sh.sh-ATT b { color: var(--el-color-warning-dark-2); }
.empty-row { padding: 8px 12px 8px 50px; font-size: 12px; color: var(--el-text-color-regular); border-bottom: 1px solid var(--el-border-color-lighter); }
.row { min-height: 44px; padding-top: 6px; padding-bottom: 6px; border-bottom: 1px solid var(--el-border-color-lighter); }
.list > :last-child { border-bottom: none; }
.row:hover, .row.hot { background: var(--el-color-primary-light-9); }
.no { width: 20px; height: 20px; border-radius: 50%; background: var(--el-fill-color-dark); color: var(--el-text-color-regular); font-size: 11px; line-height: 20px; text-align: center; }
.row.hot .no { background: var(--el-color-primary); color: #fff; }
.kt { font-size: 12px; line-height: 1.4; padding: 1px 8px; border-radius: 3px; justify-self: start; max-width: 100%; box-sizing: border-box; overflow-wrap: anywhere; border: 1px solid var(--el-border-color-lighter); background: var(--el-fill-color-light); color: var(--el-text-color-regular); }
.kt.c-SEQ { background: var(--el-color-primary-light-9); color: var(--el-color-primary); border-color: var(--el-color-primary-light-5); }
.kt.c-LINE { background: var(--el-color-warning-light-9); color: var(--el-color-warning-dark-2); border-color: var(--el-color-warning-light-5); }
.kt.c-INC { background: var(--el-color-success-light-9); color: var(--el-color-success-dark-2); border-color: var(--el-color-success-light-5); }
.kt .q { margin-left: 2px; vertical-align: -2px; cursor: help; }
.set { display: flex; flex-wrap: wrap; gap: 6px 12px; align-items: center; font-size: 12px; color: var(--el-text-color-regular); min-width: 0; }
.set .fi { display: inline-flex; align-items: center; gap: 6px; }
.set .seq-sum { display: inline-flex; align-items: center; flex-wrap: wrap; gap: 4px; font-size: 12px; color: var(--el-text-color-primary); }
.set .seq-sum i { font-style: normal; color: var(--el-text-color-placeholder); }
.set .seq-sum .off { color: var(--el-text-color-secondary); }
.set .seq-sum .cs { color: var(--el-color-warning); font-weight: 500; }
.set .seq-sum .lk { color: var(--el-text-color-secondary); }
.sd-pop { display: flex; flex-direction: column; gap: 10px; font-size: 13px; }
.sd-pop .sd-hd { font-weight: 500; font-size: 14px; }
.sd-pop .sd-row { display: flex; align-items: center; gap: 12px; }
.sd-pop .sd-row.top { align-items: flex-start; }
.sd-pop .sd-row.top .lb { line-height: 24px; }
.sd-pop .lb { width: 84px; flex: none; color: var(--el-text-color-regular); }
.sd-pop .sd-cs { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 4px; }
.sd-pop .sd-cs-in { display: flex; gap: 8px; }
.sd-pop .sd-meta { display: flex; gap: 12px; font-size: 12px; color: var(--el-text-color-secondary); }
.sd-pop .sd-meta .cnt { flex: none; white-space: nowrap; }
.sd-pop .bad { color: var(--el-color-danger); }
.sd-pop .sd-sample { color: var(--el-color-primary); }
.sd-pop .sd-warn { font-size: 12px; color: var(--el-color-warning); }
.sd-pop .sd-ft { display: flex; justify-content: flex-end; gap: 8px; }
.sd-pop .sd-ft .el-button + .el-button { margin-left: 0; }
.set .grow { padding: 0 8px; height: 24px; border-radius: 12px; background: var(--el-fill-color-light); }
.set .grow.on { color: var(--el-color-primary); background: var(--el-color-primary-light-9); }
.set .seq-short { color: var(--el-color-warning); font-size: 12px; }
.rv { font-size: 14px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.rv.blank { color: var(--el-text-color-placeholder); font-family: inherit; font-size: 12px; }
.acts { display: flex; justify-content: flex-end; }
.acts .el-button + .el-button { margin-left: 8px; }
.mono-seg :deep(.el-radio-button__inner), .mono-in :deep(.el-input__inner) { font-family: "JetBrains Mono", Consolas, monospace; }
.foot { display: flex; justify-content: space-between; align-items: center; }
:global(.rule-dlg) { max-width: calc(100vw - 32px); }
:global(.el-message a.undo) { color: var(--el-color-primary); cursor: pointer; margin-left: 8px; text-decoration: underline; }
</style>
