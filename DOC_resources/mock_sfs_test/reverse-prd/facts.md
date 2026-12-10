<!-- scripts/extract.py 출력 — 결정적 사실 계층. LLM은 이 표를 근거로만 해석한다. -->

## 1-J. 하드코딩 시크릿 노출 스캔

발견된 항목 없음 (스캔 범위 내).

## 1-H. As-Is 스냅샷 (비교 기준선)

| 항목 | 값 |
|---|---|
| 기준 커밋 | `3c9386ea452a26a6acccf9cd4ae53312bd5118f5` |
| 커밋 시점 | 2026-12-09 23:02:12 +0800 |
| 분석 파일 수 | 1 |
| 분석 파일 | `磁共振自动方案加载_v4.html` |

## 1-A. 라우트 맵

(라우트 정의 미발견)

## 1-B. 컴포넌트 분석 범위

(컴포넌트 미발견)

## 1-C. API 호출

(API 호출 미발견)

## 1-C. 비즈니스 상수

(상수 미발견)

## 1-C. 검증/차단 규칙

| 유형 | 조건 | 효과 | 근거 파일 |
|---|---|---|---|
| 입력 검증 | `!entry && optional` | 메시지 "" | `磁共振自动方案加载_v4.html` |
| 입력 검증 | `!entry.name` | 메시지 "&lt;div class="plan-entry" data-plan-entry="${text(entry.id)}"&gt;${protocolRow(entry.rows[0],first,'editor')}&lt;/div&gt;" | `磁共振自动方案加载_v4.html` |
| 입력 검증 | `!folders.length && !rules.length` | 메시지 "&lt;div class="muted-empty"&gt;${query ? '没有符合搜索条件的目录或规则' : '此目录暂无内容'}&lt;/div&gt;" | `磁共振自动方案加载_v4.html` |
| 입력 검증 | `!modal` | 메시지 "" | `磁共振自动方案加载_v4.html` |
| 입력 검증 | `!state.historyOpen` | 메시지 "" | `磁共振自动方案加载_v4.html` |
| 입력 검증 | `key === 'sex'` | 메시지 "&lt;div class="factor"&gt;&lt;div class="factor-heading"&gt;${heading}${clear}&lt;/div&gt;&lt;select id="${id}" class="control" data-factor="sex"&gt;${option('','',value)}${['男','女'].map(item =&gt; option(item,item,value)).join('')}&lt;/select&gt;&lt;/div&gt;" | `磁共振自动方案加载_v4.html` |
| 입력 검증 | `key === 'sex'` | 메시지 "" | `磁共振自动方案加载_v4.html` |
| 입력 검증 | `months > 0` | 메시지 "${months}个月" | `磁共振自动方案加载_v4.html` |
| 입력 검증 | `years > 0` | 메시지 "${years}岁" | `磁共振自动方案加载_v4.html` |

## 1-D. 화면 전환 호출

(전환 호출 미발견)

## 1-E. 사용자 노출 문구 (에러/메시지 카탈로그 원자료)

| ID | 문구 | 유형 | 노출 조건 | 근거 파일 |
|---|---|---|---|---|
| MSG-01 | ' : '';
    let control;
    if (options) control = ` | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-02 | ',
  check:' | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-03 | ',
  close:' | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-04 | ',
  config:' | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-05 | ',
  cube:' | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-06 | ',
  download:' | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-07 | ',
  exit:' | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-08 | ',
  expand:' | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-09 | ',
  file:' | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-10 | ',
  folder:' | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-11 | ',
  grid:' | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-12 | ',
  grip:' | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-13 | ',
  left:' | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-14 | ',
  library:' | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-15 | ',
  list:' | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-16 | ',
  lock:' | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-17 | ',
  minus:' | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-18 | ',
  more:' | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-19 | ',
  pencil:' | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-20 | ',
  people:' | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-21 | ',
  person:' | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-22 | ',
  save:' | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-23 | ',
  scan:' | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-24 | ',
  search:' | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-25 | ',
  settings:' | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-26 | ',
  stack:' | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-27 | ',
  upload:' | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-28 | ',
  woman:' | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-29 | ', box:' | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-30 | ', down:' | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-31 | ', plus:' | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-32 | ', right:' | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-33 | ', trash:' | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-34 | ', up:' | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-35 | 0;
  return ` | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-36 | = earliest &amp;&amp; (view.getUint32(end,true) !== 0x06054b50 \|\| end + 22 + view.getUint16(end + 20,true) !== view.byteLength)) end--;
  if (end | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-37 | = lower &amp;&amp; age | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-38 | MROC | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-39 | MROC（植入物模式） | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-40 | String(value ?? '').replace(/[&amp; | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-41 | [node.dataset.scroll,node.scrollTop]);
  $('#topbar').innerHTML = header();
  const body = state.historyRecord ? normalScan(state.historyScan,state.historyRecord.person,state.historyRecord) :
    state.view === 'blank' ? '' : state.view === 'library' ? library() : state.view === 'auto' ? autoScan() : normalScan(state.scan,patientForScan(patient(),state.scan));
  $('#screen').innerHTML = body;
  const editorLayer = state.editor ? ` | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-42 | ` : '';
  const modal = state.modal ? ` | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-43 | ` : '';
  const operatorMenu = state.menu === 'operator' ? ` | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-44 | ` : '';
  const workstationMenu = state.menu === 'workstation' ? ` | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-45 | `).join('');
  return ` | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-46 | `,'factor-dialog');
    case 'excel': return excelDialog(modal);
    case 'queue': return ` | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-47 | `,'folder-dialog');
    case 'library': return simpleDialog('新建规则库',` | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-48 | `;
    case 'started': return simpleDialog('检查已开始',` | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-49 | `;
    const open = !hiddenGroups.has(entry.id);
    return ` | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-50 | `;
    contents = ` | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-51 | `;
    else control = ` | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-52 | `;
    else if (type === 'textarea') control = ` | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-53 | `;
  const heading = ` | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-54 | `;
  else control = ` | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-55 | `;
  else if (field === 'note') control = ` | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-56 | `;
  return ` | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-57 | dB/dt | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-58 | item.trim());
  const clear = ` | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-59 | key === 'age' ? ageConditionRow(condition,index,remove(index)) : ` | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-60 | option(item,item)).join('') + ' | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-61 | protocolRow(row,index,context,selected.has(row.id))).join('') : ' | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-62 | protocolRow(row,index,record ? 'history-selected' : 'scan-selected',scan.remove.has(row.id))).join('') : ' | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-63 | row(item,item)).join('') + manual \|\| ' | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-64 | row.id === id);
  if (current | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-65 | ruijin | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-66 | rule.folder === item.id).length : protocolCount(item.protocols);
  return ` | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-67 | rule.folder === state.folder &amp;&amp; rule.name.toLowerCase().includes(query));
  if (!folders.length &amp;&amp; !rules.length) return ` | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-68 | selected.has(row.id));
    return ` | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-69 | 保存位置 | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-70 | 协议数 | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-71 | 岗位职级 | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-72 | 工作表 | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-73 | 当前处于扫描流程模拟。 | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-74 | 总时长 | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-75 | 患者数据 | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-76 | 扫描方案 | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-77 | 方案库 | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-78 | 方案库&amp;nbsp; | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-79 | 暂无可选项 | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-80 | 最近访问 | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-81 | 检查协议 | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-82 | 检查数据 | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-83 | 检查要求 | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-84 | 正在读取工作簿… | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-85 | 正常 | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-86 | 此方案没有序列 | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-87 | 清空 | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-88 | 目录名称 | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-89 | 磁共振 · 自动方案加载 · 版本二 | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-90 | 规则名称 | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-91 | 规则库名称 | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-92 | 请从上方选择并添加协议 | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-93 | 选择工作表和对应列。系统读取首个非空行作为表头，去除空白和重复值。 | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-94 | 部位 | UI 텍스트 | - | `磁共振自动方案加载_v4.html` |
| MSG-95 | .editor-plan | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-96 | .normal-scan .selected-list[data-scroll= | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-97 | auto | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-98 | between | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-99 | button | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-100 | catalog | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-101 | copy | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-102 | copyMove | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-103 | data-scan-field= | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-104 | disabled | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-105 | div | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-106 | down | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-107 | drop-after | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-108 | drop-before | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-109 | eq | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-110 | folder | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-111 | folder-open | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-112 | generic | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-113 | history-catalog | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-114 | history-region | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-115 | history-selected | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-116 | minus | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-117 | move | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-118 | normal | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-119 | person | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-120 | plus | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-121 | portrait | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-122 | region | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-123 | rule | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-124 | rule-edit | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-125 | scan-catalog | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-126 | scan-selected | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-127 | up | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-128 | woman | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-129 | 删除目录 | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-130 | 删除规则 | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-131 | 协议 | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-132 | 历史扫描界面 | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-133 | 取消选择 | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-134 | 年龄 | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-135 | 手动选择 | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-136 | 最大化 | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-137 | 正常扫描界面 | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-138 | 此目录暂无内容 | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-139 | 没有符合搜索条件的目录或规则 | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-140 | 目录已删除 | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-141 | 自动加载 | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-142 | 规则 | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-143 | 规则已删除 | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-144 | 起始值 | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-145 | 还原窗口 | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-146 | 选择 | UI 텍스트(조건부) | `코드 분기` | `磁共振自动方案加载_v4.html` |
| MSG-147 | ${label}条件 ${index + 1} | aria-label | - | `磁共振自动方案加载_v4.html` |
| MSG-148 | ${record ? '历史扫描界面' : '正常扫描界面'} | aria-label | - | `磁共振自动方案加载_v4.html` |
| MSG-149 | ${record ? text(record.name) : '已选协议'} | aria-label | - | `磁共振自动方案加载_v4.html` |
| MSG-150 | ${title} | aria-label | - | `磁共振自动方案加载_v4.html` |
| MSG-151 | Leo 技师菜单 | aria-label | - | `磁共振自动方案加载_v4.html` |
| MSG-152 | RIS 患者队列 | aria-label | - | `磁共振自动方案加载_v4.html` |
| MSG-153 | 协议管理器 | aria-label | - | `磁共振自动方案加载_v4.html` |
| MSG-154 | 历史扫描 | aria-label | - | `磁共振自动方案加载_v4.html` |
| MSG-155 | 工作站菜单 | aria-label | - | `磁共振自动方案加载_v4.html` |
| MSG-156 | 年龄条件 ${index + 1} ${description} | aria-label | - | `磁共振自动方案加载_v4.html` |
| MSG-157 | 年龄条件 ${index + 1} 单位 | aria-label | - | `磁共振自动方案加载_v4.html` |
| MSG-158 | 年龄条件 ${index + 1} 比较方式 | aria-label | - | `磁共振自动方案加载_v4.html` |
| MSG-159 | 当前目录 | aria-label | - | `磁共振自动方案加载_v4.html` |
| MSG-160 | 扫描协议 | aria-label | - | `磁共振自动方案加载_v4.html` |
| MSG-161 | 技师菜单 | aria-label | - | `磁共振自动方案加载_v4.html` |
| MSG-162 | 搜索当前目录 | aria-label | - | `磁共振自动方案加载_v4.html` |
| MSG-163 | 检查要求文字 | aria-label | - | `磁共振自动方案加载_v4.html` |
| MSG-164 | 检查部位 | aria-label | - | `磁共振自动方案加载_v4.html` |
| MSG-165 | 清空${label} | aria-label | - | `磁共振自动方案加载_v4.html` |
| MSG-166 | 编辑${label} | aria-label | - | `磁共振自动方案加载_v4.html` |
| MSG-167 | 联影医疗 | aria-label | - | `磁共振自动方案加载_v4.html` |
| MSG-168 | 自动加载扫描界面 | aria-label | - | `磁共振自动方案加载_v4.html` |
| MSG-169 | 自动方案加载 | aria-label | - | `磁共振自动方案加载_v4.html` |
| MSG-170 | 规则库 | aria-label | - | `磁共振自动方案加载_v4.html` |
| MSG-171 | 规则配置 | aria-label | - | `磁共振自动方案加载_v4.html` |
| MSG-172 | 选择 Excel 文件 | aria-label | - | `磁共振自动方案加载_v4.html` |
| MSG-173 | 部位 | aria-label | - | `磁共振自动方案加载_v4.html` |
| MSG-174 | ${description} | placeholder | - | `磁共振自动方案加载_v4.html` |
| MSG-175 | ${unit} | placeholder | - | `磁共振自动方案加载_v4.html` |
| MSG-176 | 文件夹名称 | placeholder | - | `磁共振自动方案加载_v4.html` |
| MSG-177 | 请输入申请医生 | placeholder | - | `磁共振自动方案加载_v4.html` |
| MSG-178 | 请输入规则名称 | placeholder | - | `磁共振自动方案加载_v4.html` |
| MSG-179 | 输入或选择${label} | placeholder | - | `磁共振自动方案加载_v4.html` |
| MSG-180 | 输入所有要求，我会帮你自动分类~ | placeholder | - | `磁共振自动方案加载_v4.html` |
| MSG-181 | ${months}个月 | 에러 | `months > 0` | `磁共振自动方案加载_v4.html` |
| MSG-182 | ${years}岁 | 에러 | `years > 0` | `磁共振自动方案加载_v4.html` |
| MSG-183 | &lt;div class="factor"&gt;&lt;div class="factor-heading"&gt;${heading}${clear}&lt;/div&gt;&lt;select id="${id}" class="control" data-factor="sex"&gt;${option('','',value)}${['男','女'].map(item =&gt; option(item,item,value)).join('')}&lt;/select&gt;&lt;/div&gt; | 에러 | `key === 'sex'` | `磁共振自动方案加载_v4.html` |
| MSG-184 | &lt;div class="muted-empty"&gt;${query ? '没有符合搜索条件的目录或规则' : '此目录暂无内容'}&lt;/div&gt; | 에러 | `!folders.length && !rules.length` | `磁共振自动方案加载_v4.html` |
| MSG-185 | &lt;div class="plan-entry" data-plan-entry="${text(entry.id)}"&gt;${protocolRow(entry.rows[0],first,'editor')}&lt;/div&gt; | 에러 | `!entry.name` | `磁共振自动方案加载_v4.html` |

## 1-F. 상태 관리 사용처

(전역 상태 사용 미발견)

## 1-G. 외부 연동 & 트래킹

서드파티 의존성: **해당 없음** (프레임워크 외 서비스 SDK 없음)

트래킹 호출: **[정보 없음 — 트래킹 미구현 또는 서버 측]**

<!-- 추출 통계: 라우트 0 · 컴포넌트 0 · API 0 · 상수 0 · 규칙 9 · 전환 0 · 문구 185 · 상태 0 · 트래킹 0 -->
