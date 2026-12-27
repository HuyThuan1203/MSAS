/* Bilingual display layer: numerical/structural calculations remain language-neutral.
 * Default is EN, VI is selectable. Engines retain their legacy Vietnamese audit texts
 * for compatibility and also emit structured data so English never parses Vietnamese.
 */
(function(root,factory){
 const api=factory();
 if(typeof module==='object'&&module.exports)module.exports=api;
 root.MSASI18N=api;
})(typeof globalThis!=='undefined'?globalThis:this,function(){
'use strict';
const UI={
 en:{
  data:'DATA',chooseDataset:'Select dataset',connecting:'Connecting…',upload:'Import',uploadTitle:'Import CSV, TSV, TXT, JSON or XLSX',removeTitle:'Remove imported dataset',chartTitle:'Market structure',loading:'Loading data…',indicators:'INDICATORS',structure:'Structure',inside:'Inside bar',drawToggle:'Drawing tools',candidates:'Candidates',timeline:'Replay timeline',replaySpeed:'SPEED',play:'Play',pause:'Pause',firstCandle:'First candle',previousCandle:'Previous candle',nextCandle:'Next candle',closed:'CLOSED CANDLES',notifications:'Notifications',updatedOnClose:'Updated after each candle closes',candleClose:'LAST CLOSED CANDLE',latestEvents:'RECENT EVENTS',awaiting:'AWAITING DATA',noneCategory:'CANDLE CLOSED',noneCount:'NO NEW SIGNAL',noSignal:'No new structural event',noSignalDetail:'The candle has closed. No new Swing or market-structure change has been confirmed.',closeMeta:'CLOSED CANDLE {time}',eventCount:'{count} events',atCandle:'{count} ON THIS CANDLE',emptyEvents:'No previous structural events. Move forward to see events when candles close.',jumpTo:'Jump to {time}',replay:'REPLAY',chartAria:'Candlestick chart and market-structure overlays',feedAria:'Replay event notifications',timeframeAria:'Replay timeline',mappingTitle:'Confirm column mapping',mappingReason:'Could not identify the source columns with confidence.',timestamp:'Timestamp',volumeOptional:'Volume (optional)',dateOrder:'Date format',dateAuto:'Auto-detect',dateDMY:'DD/MM/YYYY',dateMDY:'MM/DD/YYYY',mappingPreview:'Preview of the first three rows · verify column assignments before applying',cancel:'Cancel',applyMapping:'Apply mapping',noVolume:'(No volume)',chooseColumn:'-- Select a column --',unnamedColumn:'(unnamed)',dateAndTime:'Date + time',dragHint:'Drop a data file to import',loadingDataset:'Loading dataset',metaCandles:'{count} candles',metaGap:'{count} irregular interval(s)',metaMain:'Main',metaInternal:'Internal',metaPending:'pending confirmation',metaUp:'UP',metaDown:'DOWN',metaUnknown:'UNKNOWN',imported:'Imported {name} · {count} candles · {volume} volume.',volumeYes:'with',volumeNo:'without',gapsWarning:'Imported {count} candles. {gaps} irregular time interval(s); no synthetic candles were created.',loadFailed:'Could not open dataset: {message}',uploadFailed:'Could not import {name}: {message}',serverUnavailable:'Cannot connect to the application server: {message}',invalidServer:'The server returned an invalid response.',requestFailed:'The request failed.',invalidCandles:'No valid candles in this dataset.',invalidOHLC:'Invalid normalized OHLC data.',importRemoved:'Imported dataset removed.',confirmRemove:'Remove the selected imported dataset? The original file on your computer will not be affected.',mappingMissing:'Choose Timestamp, Open, High, Low and Close before continuing.',mappingHint:'Confirm the source columns to avoid incorrectly assigning prices.',fileNotRecognized:'Input could not be validated. Check the file, column mapping, timestamp or OHLC values.',errorMapping:'Column mapping is required.',errorDate:'Ambiguous date order. Select DMY or MDY.',errorOHLC:'OHLC values are inconsistent. Check the affected source row.',errorTimes:'Timestamps are duplicated or not in ascending order.',errorLarge:'File exceeds the allowed size or row limit.',errorUnsupported:'Unsupported input format.',errorGeneral:'Unable to process the input. Check source file and format.',tooltipOpen:'Open',tooltipHigh:'High',tooltipLow:'Low',tooltipClose:'Close',tooltipVolume:'Volume',warmup:'WARM-UP',forming:'FORMING',live_syncing:'SYNCING',returnLive:'Return to live',liveGroup:'Live market data',samplesGroup:'Samples & imports',liveProvider:'Provider',liveSymbol:'Symbol',liveTimeframe:'Timeframe',liveConnect:'Open live',liveCustom:'Live: custom symbol…',live_connecting:'CONNECTING',live_backfilling:'BACKFILLING',live_live:'LIVE',live_reconnecting:'RECONNECTING',live_source_changed:'SOURCE CHANGED',live_gap:'GAP',noticeLoading:'Loading {name}…',noticeRepair:'{gaps} gap(s) in the history: fetching the missing candles. Labels may change once they arrive.',noticeFailed:'Could not open {name}. The chart behind is the previous series and is not updating.',noticeMissing:'{gaps} gap(s): the exchange returned no candles there. Nothing was made up.',live_offline:'OFFLINE',live_error:'ERROR',live_stale:'STALE',liveFormingCandle:'forming (not analysed)',liveSourceChanged:'Data source changed: history reloaded as a new series.',liveFailed:'Live data error: {message}',liveStorage:'Stored in {path}',drawCursor:'Cursor (Esc)',drawTrend:'Trend line (Alt+T)',drawRay:'Ray (Alt+R)',drawHLine:'Horizontal line (Alt+H)',drawVLine:'Vertical line (Alt+V)',drawRect:'Rectangle zone (Alt+B)',drawFib:'Fibonacci retracement (Alt+F)',drawMeasure:'Price range measure (Alt+M)',drawText:'Text note',drawMagnet:'Magnet: snap to Open/High/Low/Close',drawColor:'Drawing colour',drawHide:'Hide / show drawings',drawClear:'Remove all drawings',drawClearConfirm:'Remove all drawings on this chart?',drawTextPrompt:'Type a note, Enter to save',drawBars:'bars',feedHide:'Hide notifications',feedShow:'Show notifications',feedNew:'{count} new'
 },
 vi:{
  data:'DỮ LIỆU',chooseDataset:'Chọn bộ dữ liệu',connecting:'Đang kết nối…',upload:'Nạp file',uploadTitle:'Nạp CSV, TSV, TXT, JSON hoặc XLSX',removeTitle:'Xóa bộ dữ liệu đã nhập',chartTitle:'Biểu đồ cấu trúc',loading:'Đang tải dữ liệu…',indicators:'CHỈ BÁO',structure:'Cấu trúc',inside:'Inside bar',drawToggle:'Công cụ vẽ',candidates:'Ứng viên',timeline:'Thanh thời gian phát lại',replaySpeed:'TỐC ĐỘ',play:'Phát',pause:'Dừng',firstCandle:'Nến đầu tiên',previousCandle:'Nến trước',nextCandle:'Nến tiếp theo',closed:'NẾN ĐÃ ĐÓNG',notifications:'Thông báo',updatedOnClose:'Cập nhật khi nến đóng',candleClose:'MỐC NẾN ĐÃ ĐÓNG',latestEvents:'SỰ KIỆN GẦN ĐÂY',awaiting:'ĐANG CHỜ DỮ LIỆU',noneCategory:'NẾN ĐÃ ĐÓNG',noneCount:'CHƯA CÓ TÍN HIỆU',noSignal:'Chưa có tín hiệu cấu trúc mới',noSignalDetail:'Nến đã đóng. Không phát sinh Swing hoặc thay đổi cấu trúc mới tại thời điểm này.',closeMeta:'NẾN {time} ĐÃ ĐÓNG',eventCount:'{count} sự kiện',atCandle:'{count} TẠI NẾN NÀY',emptyEvents:'Chưa có sự kiện cấu trúc trước đó. Tiến thêm nến để quan sát diễn biến.',jumpTo:'Chuyển đến {time}',replay:'PHÁT LẠI',chartAria:'Biểu đồ nến và cấu trúc thị trường',feedAria:'Thông báo sự kiện phát lại',timeframeAria:'Thanh thời gian phát lại',mappingTitle:'Xác nhận ánh xạ cột',mappingReason:'Không thể tự nhận diện tên cột một cách chắc chắn.',timestamp:'Thời gian',volumeOptional:'Volume (tùy chọn)',dateOrder:'Thứ tự ngày/tháng',dateAuto:'Tự nhận diện',dateDMY:'DD/MM/YYYY',dateMDY:'MM/DD/YYYY',mappingPreview:'Xem trước ba hàng đầu · đối chiếu cột trước khi áp dụng',cancel:'Hủy',applyMapping:'Áp dụng ánh xạ',noVolume:'(Không có Volume)',chooseColumn:'-- Chọn cột --',unnamedColumn:'(không tên)',dateAndTime:'Ngày + giờ',dragHint:'Thả file dữ liệu để nạp',loadingDataset:'Đang tải dữ liệu',metaCandles:'{count} nến',metaGap:'{count} khoảng lệch nhịp',metaMain:'Chính',metaInternal:'Phụ',metaPending:'chờ xác nhận',metaUp:'TĂNG',metaDown:'GIẢM',metaUnknown:'CHƯA RÕ',imported:'Đã nạp {name} · {count} nến · {volume} Volume.',volumeYes:'có',volumeNo:'không có',gapsWarning:'Đã nạp {count} nến. Có {gaps} khoảng lệch nhịp; không tạo nến giả.',loadFailed:'Không thể mở dữ liệu: {message}',uploadFailed:'Không thể nạp {name}: {message}',serverUnavailable:'Không kết nối được máy chủ: {message}',invalidServer:'Máy chủ trả về dữ liệu không hợp lệ.',requestFailed:'Yêu cầu thất bại.',invalidCandles:'Nguồn dữ liệu không có nến hợp lệ.',invalidOHLC:'OHLC không hợp lệ sau chuẩn hóa.',importRemoved:'Đã xóa bộ dữ liệu đã nạp.',confirmRemove:'Xóa bộ dữ liệu đã chọn? File gốc trên máy không bị ảnh hưởng.',mappingMissing:'Cần chọn đủ Timestamp, Open, High, Low và Close.',mappingHint:'Hãy xác nhận ánh xạ cột để tránh chọn nhầm giá.',fileNotRecognized:'Không thể kiểm tra dữ liệu. Hãy kiểm tra file, ánh xạ cột, timestamp hoặc OHLC.',errorMapping:'Cần xác nhận ánh xạ cột.',errorDate:'Ngày tháng không rõ thứ tự. Chọn DMY hoặc MDY.',errorOHLC:'Dữ liệu OHLC không nhất quán. Kiểm tra dòng nguồn.',errorTimes:'Timestamp bị trùng hoặc không tăng.',errorLarge:'File vượt giới hạn dung lượng hoặc số nến.',errorUnsupported:'Định dạng chưa hỗ trợ.',errorGeneral:'Không thể xử lý dữ liệu. Kiểm tra nguồn và định dạng.',tooltipOpen:'Open',tooltipHigh:'High',tooltipLow:'Low',tooltipClose:'Close',tooltipVolume:'Volume',warmup:'CHƯA ĐỦ LỊCH SỬ',forming:'ĐANG TẠO',live_syncing:'ĐANG ĐỒNG BỘ',returnLive:'Về trực tiếp',liveGroup:'Dữ liệu thị trường trực tiếp',samplesGroup:'Dữ liệu mẫu & file nạp',liveProvider:'Nguồn',liveSymbol:'Mã',liveTimeframe:'Khung',liveConnect:'Mở trực tiếp',liveCustom:'Trực tiếp: mã tự chọn…',live_connecting:'ĐANG KẾT NỐI',live_backfilling:'ĐANG BÙ DỮ LIỆU',live_live:'TRỰC TIẾP',live_reconnecting:'ĐANG KẾT NỐI LẠI',live_source_changed:'ĐỔI NGUỒN',live_gap:'THIẾU NẾN',noticeLoading:'Đang tải {name}…',noticeRepair:'Lịch sử thiếu {gaps} đoạn nến: đang tải bù. Nhãn có thể thay đổi khi đủ nến.',noticeFailed:'Không mở được {name}. Chart phía sau là chuỗi cũ và không cập nhật.',noticeMissing:'Thiếu {gaps} đoạn nến: sàn không trả về dữ liệu ở đó. Không tạo nến giả.',live_offline:'NGOẠI TUYẾN',live_error:'LỖI',live_stale:'CHẬM',liveFormingCandle:'đang hình thành (không phân tích)',liveSourceChanged:'Đã đổi nguồn dữ liệu: tải lại lịch sử như chuỗi mới.',liveFailed:'Lỗi dữ liệu trực tiếp: {message}',liveStorage:'Lưu tại {path}',drawCursor:'Con trỏ (Esc)',drawTrend:'Đường xu hướng (Alt+T)',drawRay:'Tia (Alt+R)',drawHLine:'Đường ngang (Alt+H)',drawVLine:'Đường dọc (Alt+V)',drawRect:'Vùng chữ nhật (Alt+B)',drawFib:'Fibonacci thoái lui (Alt+F)',drawMeasure:'Đo khoảng giá (Alt+M)',drawText:'Ghi chú chữ',drawMagnet:'Nam châm: bắt vào Open/High/Low/Close',drawColor:'Màu nét vẽ',drawHide:'Ẩn / hiện hình vẽ',drawClear:'Xóa tất cả hình vẽ',drawClearConfirm:'Xóa tất cả hình vẽ trên biểu đồ này?',drawTextPrompt:'Nhập ghi chú, Enter để lưu',drawBars:'nến',feedHide:'Ẩn thông báo',feedShow:'Hiện thông báo',feedNew:'{count} mới'
 }
};
// Current-state labels live outside the event translator, so a candle without
// an event still reports both structure layers and the exact active pivots.
Object.assign(UI.en,{
 majorLabel:'MAIN / MAJOR',internalLabel:'INTERNAL',currentStatus:'STRUCTURE AT THIS CANDLE CLOSE',
 majorHighLabel:'Major High',majorLowLabel:'Major Low',notConfirmed:'Not confirmed',
 statePending:'Pending new Major pivot',stateConfirmed:'Confirmed',statusAt:'at {time}',
});
Object.assign(UI.vi,{
 majorLabel:'CẤU TRÚC CHÍNH',internalLabel:'CẤU TRÚC PHỤ',currentStatus:'TRẠNG THÁI SAU NẾN ĐÃ ĐÓNG',
 majorHighLabel:'Đỉnh quan trọng',majorLowLabel:'Đáy quan trọng',notConfirmed:'Chưa xác nhận',
 statePending:'Chờ Major mới',stateConfirmed:'Đã xác nhận',statusAt:'lúc {time}',
});
Object.assign(UI.en,{
 exportSnapshot:'JSON',exportTitle:'Export current closed-candle analysis and visible history',exportDone:'Analysis snapshot exported.',
 helpTitle:'Using MSAS Offline',helpIntro:'All price files stay inside this browser tab. No server, accounts or network requests.',
 helpFiles:'Supported formats: CSV, TSV, TXT, JSON, JSONL and XLSX. Volume is optional. Each row represents one CLOSED candle.',
 helpMapping:'If columns or dates are unclear, confirm their mapping and DMY/MDY in the dialog. Duplicated timestamps and invalid OHLC are rejected.',
 helpSession:'Imported files are held in this tab only. Export a JSON analysis snapshot before closing. This is REPLAY, not live exchange data.',
 helpRule:'Major/Internal logic is provisional based on the PPT examples. Unknown trend stays UNKNOWN; no lookahead or trading advice.',closeHelp:'Close'
});
Object.assign(UI.vi,{
 exportSnapshot:'JSON',exportTitle:'Xuất kết quả cấu trúc tại nến hiện tại cùng lịch sử đã xem',exportDone:'Đã xuất kết quả phân tích.',
 helpTitle:'Hướng dẫn MSAS Offline',helpIntro:'Dữ liệu giá chỉ ở trong tab trình duyệt này. Không gửi lên máy chủ, không cần mạng.',
 helpFiles:'Hỗ trợ CSV, TSV, TXT, JSON, JSONL và XLSX. Volume có thể không có. Mỗi dòng là một nến ĐÃ ĐÓNG.',
 helpMapping:'Nếu tên cột hoặc ngày tháng chưa rõ, hãy chọn ánh xạ và DMY/MDY. Dữ liệu trùng thời gian hoặc OHLC sai sẽ bị từ chối.',
 helpSession:'Dữ liệu nhập chỉ lưu trong tab đang mở. Hãy xuất JSON trước khi đóng. Đây là phát lại, KHÔNG phải dữ liệu trực tiếp.',
 helpRule:'Major/Internal dùng quy tắc PPT đang ở mức tạm thời. Không xác định là UNKNOWN, không tự gọi sideway; không nhìn trước nến.',closeHelp:'Đóng'
});
// Source-locked MSS/CISD labels; VI is authored, not machine-translated.
Object.assign(UI.en,{
 noSignal:'No new major structure signal',
 noSignalDetail:'No S+, C, B or structural level update on this closed candle. Current Main/Internal states remain visible above.',
 noneCount:'NO MAJOR SIGNAL',latestEvents:'KEY STRUCTURAL EVENTS'
});
Object.assign(UI.vi,{
 noSignal:'Không có tín hiệu cấu trúc quan trọng mới',
 noSignalDetail:'Nến này không có S+, C, B hoặc cập nhật Major. Xem trạng thái cấu trúc chính/phụ đang hiệu lực phía trên.',
 noneCount:'KHÔNG CÓ TÍN HIỆU CHÍNH',latestEvents:'SỰ KIỆN CẤU TRÚC CHÍNH'
});
// V7 settings panel and live-status badge (display only; never affects calculations or alerts).
Object.assign(UI.en,{
 settings:'Settings',settingsTitle:'Display settings',settingsClose:'Close',settingsReset:'Reset display settings',
 settingsNote:'Display switches never change calculations, events or alerts. The only exception is the MSS pullback filter under Structure layers: it changes the structure calculation and is stored separately.',
 gSource:'Data source & instrument',gChart:'Chart display',gStructure:'Structure layers',gDrawings:'Drawings & tools',gAppearance:'Appearance & language',gAdvanced:'Advanced diagnostics',
 srcDataset:'Dataset',srcProvider:'Provider',srcSymbol:'Symbol',srcTimeframe:'Timeframe',srcTransport:'Transport',srcStatus:'Feed status',srcFresh:'Freshness',srcNone:'—',
 transportWs:'WebSocket',transportRest:'REST polling',transportReplay:'Offline replay',
 lyVolume:'Volume bars',lyPrices:'Price labels (axis, last price, level values)',lyFeed:'Notification panel',
 lyMhml:'Main levels MH / ML',lyInternal:'Internal levels iSH / iSL',lySwings:'Swing points SH / SL and path',lyFvg:'FVG strength on MSS/CISD labels',lyFvgZones:'FVG zones',lyInside:'Inside Bars',
 lyReversal:'Major reversal (MSS/CISD)',toggleReversal:'Major reversal',
 lyDrawTools:'Drawing toolbar',lyDrawNote:'Drawings stay saved when the toolbar is hidden.',
 lyCandidates:'Candidate swings (raw)',lyAdvPanels:'Internal structure panels',lyDiag:'Diagnostics mode',lyDiagOn:'On (?diagnostics=1)',lyDiagOff:'Off',
 langLabel:'Language',themeNote:'Chart colours are fixed: solid canvas, no grid.',exportJson:'Export analysis JSON',
 live_delayed:'DELAYED',live_market_closed:'MARKET CLOSED',followLive:'LIVE ▸',followLatest:'Latest ▸',followTitle:'Return to the newest candle and follow it',
 autoScale:'Auto Scale',autoScaleTitle:'Reset the price axis to automatic scaling (R, or double-click the price axis). The time window is not changed.',goLive:'Go to Live',goLatest:'Go to Latest',goLiveTitle:'Return the time window to the newest candle and follow it (End). The price scale is not changed.',
 freshAge:'{age} ago',freshUnknown:'age n/a',
 live_cached:'CACHED',live_uncertain:'UNCERTAIN',live_unverified:'AGE UNKNOWN',
 contGaps:'{count} gap(s)',contUncertain:'gaps',contUncertainLong:'uncertain, {count} unresolved gap(s)',contContinuous:'continuous',
 tipFeed:'Feed: source age {age}, transport {transport}',tipStructure:'Structure: {state}',tipCached:'Cached: provider unreachable, showing stored closed history (not live).',
 srcContinuity:'Structural continuity',
 aboutApp:'MSAS {version}',aboutUnknown:'version unknown',aboutSchema:'schema {schema}',aboutCommit:'commit {commit}',aboutStandalone:'standalone offline page',aboutDesktop:'desktop app',aboutServer:'local server',
 viewPreset:'View preset',presetCompact:'Compact view',presetFull:'Full analysis',
 presetNote:'Compact: Main trend, MH / ML and S+ alerts. Full analysis: every layer of the earlier default view. Switches below change single layers.'
});
Object.assign(UI.vi,{
 settings:'Cài đặt',settingsTitle:'Cài đặt hiển thị',settingsClose:'Đóng',settingsReset:'Đặt lại hiển thị',
 settingsNote:'Các công tắc hiển thị không đổi phép tính, sự kiện hay cảnh báo. Ngoại lệ duy nhất là bộ lọc nhịp hồi MSS trong nhóm Lớp cấu trúc: bộ lọc này đổi phép tính cấu trúc và được lưu riêng.',
 gSource:'Nguồn dữ liệu & công cụ',gChart:'Hiển thị biểu đồ',gStructure:'Lớp cấu trúc',gDrawings:'Vẽ & công cụ',gAppearance:'Giao diện & ngôn ngữ',gAdvanced:'Chẩn đoán nâng cao',
 srcDataset:'Bộ dữ liệu',srcProvider:'Nhà cung cấp',srcSymbol:'Mã',srcTimeframe:'Khung thời gian',srcTransport:'Kênh truyền',srcStatus:'Trạng thái nguồn',srcFresh:'Độ mới',srcNone:'—',
 transportWs:'WebSocket',transportRest:'REST định kỳ',transportReplay:'Phát lại ngoại tuyến',
 lyVolume:'Cột khối lượng',lyPrices:'Nhãn giá (trục, giá cuối, giá mức)',lyFeed:'Bảng thông báo',
 lyMhml:'Mức chính MH / ML',lyInternal:'Mức phụ iSH / iSL',lySwings:'Điểm swing SH / SL và đường nối',lyFvg:'Độ mạnh FVG trên nhãn MSS/CISD',lyFvgZones:'Vùng FVG',lyInside:'Nến Inside Bar',
 lyReversal:'Đảo chiều Major (MSS/CISD)',toggleReversal:'Đảo chiều Major',
 lyDrawTools:'Thanh công cụ vẽ',lyDrawNote:'Hình vẽ vẫn được lưu khi ẩn thanh công cụ.',
 lyCandidates:'Swing ứng viên (thô)',lyAdvPanels:'Bảng cấu trúc phụ',lyDiag:'Chế độ chẩn đoán',lyDiagOn:'Bật (?diagnostics=1)',lyDiagOff:'Tắt',
 langLabel:'Ngôn ngữ',themeNote:'Màu biểu đồ cố định: nền đặc, không lưới.',exportJson:'Xuất JSON phân tích',
 live_delayed:'TRỄ',live_market_closed:'THỊ TRƯỜNG ĐÓNG',followLive:'TRỰC TIẾP ▸',followLatest:'Mới nhất ▸',followTitle:'Quay về nến mới nhất và theo dõi',
 autoScale:'Tự động co giãn',autoScaleTitle:'Đặt lại trục giá về tự động co giãn (phím R, hoặc nhấp đúp trục giá). Không đổi cửa sổ thời gian.',goLive:'Về trực tiếp',goLatest:'Về nến mới nhất',goLiveTitle:'Đưa cửa sổ thời gian về nến mới nhất và theo dõi (phím End). Không đổi thang giá.',
 freshAge:'{age} trước',freshUnknown:'chưa có độ mới',
 live_cached:'BỘ NHỚ ĐỆM',live_uncertain:'CHƯA CHẮC',live_unverified:'CHƯA RÕ ĐỘ MỚI',
 contGaps:'thiếu {count} đoạn',contUncertain:'có đoạn thiếu',contUncertainLong:'chưa chắc chắn, {count} đoạn thiếu chưa bù',contContinuous:'liên tục',
 tipFeed:'Nguồn: độ mới {age}, kênh {transport}',tipStructure:'Cấu trúc: {state}',tipCached:'Bộ nhớ đệm: không kết nối được nguồn, đang hiển thị lịch sử nến đã đóng được lưu (không trực tiếp).',
 srcContinuity:'Tính liên tục cấu trúc',
 aboutApp:'MSAS {version}',aboutUnknown:'chưa rõ phiên bản',aboutSchema:'lược đồ {schema}',aboutCommit:'commit {commit}',aboutStandalone:'trang độc lập ngoại tuyến',aboutDesktop:'ứng dụng máy tính',aboutServer:'máy chủ cục bộ',
 viewPreset:'Chế độ xem',presetCompact:'Xem gọn',presetFull:'Phân tích đầy đủ',
 presetNote:'Xem gọn: xu hướng Chính, MH / ML và cảnh báo S+. Phân tích đầy đủ: mọi lớp của chế độ mặc định cũ. Các công tắc bên dưới đổi từng lớp.'
});
// Feedback B1 "Slate Atelier" shell, Major event stream (Event Rail), one active reversal annotation. EN default; VI authored.
Object.assign(UI.en,{
 streamTitle:'Major event stream',activeBadge:'ACTIVE ON CHART',supersededBadge:'superseded on chart',
 historicalAudit:'Historical audit',auditCount:'{count} events',auditEmpty:'No events at or before this candle.',auditCap:'Showing the newest {shown} of {count}. The JSON export has every event.',
 noActiveTitle:'No active Major reversal',noActiveDetail:'No confirmed S+ (MSS) has closed in this view yet. An early CISD B or a wick-only C is kept in the audit but is never a Major reversal. MH / ML stay on the chart.',
 thisCandle:'THIS CANDLE',alertLabel:'ALERT',railAria:'Major event stream',railNew:'New',
 announceReversal:'{word} {dir} at {time}',
 modeLive:'LIVE',modeReplay:'REPLAY',modeAria:'Data mode',modeLiveTitle:'Follow the live series (Go to Live). Needs a configured live feed.',modeReplayTitle:'Replay: step back from the newest candle. Offline datasets are always replays.',
 insideTitle:'Candles that stay inside the range of an earlier mother candle',reversalTitle:'The latest confirmed Major reversal (MSS S+)',rawTitle:'Swing points that are not accepted as structure yet',overlays:'OVERLAYS',layersMenu:'Layers',layersMenuTitle:'Chart layers',
 toolCrosshair:'Crosshair',toolCrosshairTitle:'Show or hide the crosshair and OHLC tooltip (C)',toolPan:'Pan',toolPanTitle:'Pan / select: leave any drawing tool. Drag the plot to pan in time and price.',
 zoomIn:'Zoom in',zoomOut:'Zoom out',zoomInTitle:'Zoom in (+)',zoomOutTitle:'Zoom out (-)',
 helpButton:'Help',helpOpenTitle:'Help and data format',chipMajor:'MAJOR',chipInternal:'INTERNAL',chartTools:'Chart tools',topbarAria:'MSAS toolbar',
 railShortcut:'Event stream (E)',importShort:'Import',chartSource:'Data and instrument',
 sheetOpen:'Event stream: tap to expand',sheetClose:'Event stream: tap to collapse'
});
Object.assign(UI.en,{
 fvgPanelTitle:'Eligible FVG',fvgEmpty:'No FVG passes the display policy at this candle.',
 fvgSummary:'Raw {raw} · shown {shown} · hidden {hidden}',fvgKnown:'known at {time}',fvgMore:'(+{count} more FVG in the panel)',
 fvgReason_FUTURE:'not closed yet',fvgReason_NO_CONFIRMED_PAIR:'no confirmed Major leg',fvgReason_OUTSIDE_MAJOR_LEG:'outside the Major leg',
 fvgReason_OUTSIDE_MAJOR_PRICE:'outside the Major price band',fvgReason_WEAK:'weak',fvgReason_WRONG_LEG_DIRECTION:'against the Major leg',
 fvgReason_INVALID_METRICS:'invalid metrics',fvgReason_GAP_TOO_SMALL:'gap too small',
 fvgExplain:'Strong FVG {dir} at {time} — gap {gap}; gap / candle 2 range {gapRange2}% ≥ {min}% (proposed); candle 2 body {body2} > candle 3 body {body3}; candle 3 body {body3Ratio}% of its range ≥ {minBody}%; upper / lower wick {upper}% / {lower}%; direction aligned with the active Major leg {leg}.'
});
Object.assign(UI.vi,{
 fvgPanelTitle:'FVG đủ điều kiện',fvgEmpty:'Không có FVG nào đạt chính sách hiển thị tại nến này.',
 fvgSummary:'Thô {raw} · hiển thị {shown} · ẩn {hidden}',fvgKnown:'biết lúc {time}',fvgMore:'(+{count} FVG khác trong bảng)',
 fvgReason_FUTURE:'chưa đóng',fvgReason_NO_CONFIRMED_PAIR:'chưa có chặng Major xác nhận',fvgReason_OUTSIDE_MAJOR_LEG:'ngoài chặng Major',
 fvgReason_OUTSIDE_MAJOR_PRICE:'ngoài dải giá Major',fvgReason_WEAK:'yếu',fvgReason_WRONG_LEG_DIRECTION:'ngược chặng Major',
 fvgReason_INVALID_METRICS:'số đo không hợp lệ',fvgReason_GAP_TOO_SMALL:'khoảng trống quá nhỏ',
 fvgExplain:'FVG mạnh {dir} lúc {time} — khoảng trống {gap}; khoảng trống / biên độ nến 2 = {gapRange2}% ≥ {min}% (đề xuất); thân nến 2 {body2} > thân nến 3 {body3}; thân nến 3 chiếm {body3Ratio}% biên độ ≥ {minBody}%; râu trên / dưới {upper}% / {lower}%; cùng hướng với chặng Major đang hiệu lực {leg}.'
});
Object.assign(UI.vi,{
 streamTitle:'Dòng sự kiện chính',activeBadge:'ĐANG HIỆN TRÊN BIỂU ĐỒ',supersededBadge:'đã bị thay trên biểu đồ',
 historicalAudit:'Nhật ký lịch sử',auditCount:'{count} sự kiện',auditEmpty:'Chưa có sự kiện tại hoặc trước nến này.',auditCap:'Hiển thị {shown} sự kiện mới nhất trong {count}. File JSON có đầy đủ.',
 noActiveTitle:'Chưa có đảo chiều Major đang hiệu lực',noActiveDetail:'Chưa có S+ (MSS) đã xác nhận nào đóng trong khung xem này. CISD B sớm hoặc C chỉ-râu chỉ nằm trong nhật ký, không bao giờ là đảo chiều Major. MH / ML vẫn hiển thị trên biểu đồ.',
 thisCandle:'NẾN NÀY',alertLabel:'CẢNH BÁO',railAria:'Dòng sự kiện chính',railNew:'Mới',
 announceReversal:'{word} {dir} lúc {time}',
 modeLive:'TRỰC TIẾP',modeReplay:'PHÁT LẠI',modeAria:'Chế độ dữ liệu',modeLiveTitle:'Theo dõi chuỗi trực tiếp (Về trực tiếp). Cần cấu hình nguồn trực tiếp.',modeReplayTitle:'Phát lại: lùi khỏi nến mới nhất. Bộ dữ liệu ngoại tuyến luôn là phát lại.',
 insideTitle:'Các nến nằm trọn trong biên độ của một nến mẹ trước đó',reversalTitle:'Đảo chiều Major mới nhất đã xác nhận (MSS S+)',rawTitle:'Các điểm swing chưa được chấp nhận vào cấu trúc',overlays:'LỚP PHỦ',layersMenu:'Lớp',layersMenuTitle:'Các lớp trên biểu đồ',
 toolCrosshair:'Đường tâm',toolCrosshairTitle:'Bật/tắt đường tâm và bảng OHLC (C)',toolPan:'Kéo',toolPanTitle:'Kéo / chọn: thoát mọi công cụ vẽ. Kéo biểu đồ để dịch thời gian và giá.',
 zoomIn:'Phóng to',zoomOut:'Thu nhỏ',zoomInTitle:'Phóng to (+)',zoomOutTitle:'Thu nhỏ (-)',
 helpButton:'Trợ giúp',helpOpenTitle:'Trợ giúp và định dạng dữ liệu',chipMajor:'CHÍNH',chipInternal:'PHỤ',chartTools:'Công cụ biểu đồ',topbarAria:'Thanh công cụ MSAS',
 railShortcut:'Dòng sự kiện (E)',importShort:'Nạp file',chartSource:'Dữ liệu và công cụ',
 sheetOpen:'Dòng sự kiện: chạm để mở rộng',sheetClose:'Dòng sự kiện: chạm để thu gọn'
});

// Feedback 3 (docs/v7/FEEDBACK3_SPEC.md): MSS pullback filter (delta) setting, delta line, pending MSS. All wording is authored here for EN and VI.
Object.assign(UI.en,{
 structTitle:'MSS pullback filter (delta)',structMin:'Min delta (%)',structMax:'Max delta (%)',
 structExplain:'delta = 2y/(x1+x2) measures the pullback before a new Major edge. When delta is outside the range, the Major pivot moves back one swing. 0 to 200 % accepts every pullback.',
 structReset:'Reset delta to 20 / 40',structRange:'0 to 200',
 structErr_required:'Enter both values as numbers.',structErr_range:'Values must be between 0 and 200.',structErr_order:'Min must be lower than max.',
 structApplied:'Applied {min}-{max} % to the whole series.',
 structServerNote:'Push alerts use the server configuration (realtime.mss_delta_min_pct / mss_delta_max_pct), not this setting.',
 pbAccepted:'Delta {delta}% ({min}-{max}%): level 1 kept ({price}, {time})',
 pbSmall:'Delta {delta}% ({min}-{max}%): pullback too small, moved back to level 2 ({price}, {time})',
 pbDeep:'Delta {delta}% ({min}-{max}%): pullback too deep, moved back to level 2 ({price}, {time})',
 pbFlat:'Delta undefined: the swings do not form a staircase; level 1 kept ({price}, {time})',
 pbFew:'Delta undefined: fewer than four accepted swings; level 1 kept ({price}, {time})',
 pbTip:'x1 {x1} · y {y} · x2 {x2}',
 pendingBelow:'MSS pending: Close must be below {level}',pendingAbove:'MSS pending: Close must be above {level}',
 pendingDetail:'The Close passed the Major {which} {major} while held by an Inside Bar range. Main stays {main} until a candle outside the range closes beyond {level}.',
 pendingChip:'PENDING {arrow} {level}',pendingLow:'Low',pendingHigh:'High',
 mssPendingTitle:'MSS pending (Inside Bar)',
 mssPendingDetail:'Close {close} passed Major {which} {major} but is still held by the Inside Bar range of mother candle {time}. A Close {side} {level} outside the range confirms the MSS. Main is unchanged.',
 mssMovedTitle:'MSS pending: confirm level moved',
 mssMovedDetail:'A further Inside Bar range (mother candle {time}) moved the confirm level from {from} to {level}. A Close {side} {level} outside the range confirms the MSS. Major {which} {major} and Main are unchanged.',
 mssCancelTitle:'Pending MSS cancelled',
 mssCancelRange:'The Inside Bar range broke on the opposite side. Major {which} {major} stays valid.',
 mssCancelMajor:'Major {which} {major} is no longer the active level.',
 sideBelow:'below',sideAbove:'above',
 mssGatedDetail:'Confirmed after an Inside Bar: a candle outside the range closed {side} the mother candle edge {level} (original Major {major}, pending since {since}).'
});
Object.assign(UI.vi,{
 structTitle:'Bộ lọc nhịp hồi MSS (delta)',structMin:'Delta tối thiểu (%)',structMax:'Delta tối đa (%)',
 structExplain:'delta = 2y/(x1+x2) đo độ sâu nhịp hồi trước đỉnh/đáy Major mới. Khi delta nằm ngoài khoảng cho phép, Major lùi về một swing. 0 đến 200 % chấp nhận mọi nhịp hồi.',
 structReset:'Đặt lại delta về 20 / 40',structRange:'0 đến 200',
 structErr_required:'Hãy nhập cả hai giá trị dạng số.',structErr_range:'Giá trị phải nằm trong khoảng 0 đến 200.',structErr_order:'Giá trị tối thiểu phải nhỏ hơn tối đa.',
 structApplied:'Đã áp dụng {min}-{max} % cho toàn bộ chuỗi.',
 structServerNote:'Cảnh báo đẩy dùng cấu hình máy chủ (realtime.mss_delta_min_pct / mss_delta_max_pct), không dùng cài đặt này.',
 pbAccepted:'Delta {delta}% ({min}-{max}%): giữ mức 1 ({price}, {time})',
 pbSmall:'Delta {delta}% ({min}-{max}%): nhịp hồi quá nhỏ, lùi về mức 2 ({price}, {time})',
 pbDeep:'Delta {delta}% ({min}-{max}%): nhịp hồi quá sâu, lùi về mức 2 ({price}, {time})',
 pbFlat:'Delta không xác định: các swing không tạo thành bậc thang; giữ mức 1 ({price}, {time})',
 pbFew:'Delta không xác định: chưa đủ bốn swing đã chấp nhận; giữ mức 1 ({price}, {time})',
 pbTip:'x1 {x1} · y {y} · x2 {x2}',
 pendingBelow:'MSS chờ xác nhận: Close phải thấp hơn {level}',pendingAbove:'MSS chờ xác nhận: Close phải cao hơn {level}',
 pendingDetail:'Giá đóng đã vượt Major {which} {major} nhưng còn nằm trong phạm vi Inside Bar. Cấu trúc chính giữ {main} cho đến khi một nến nằm ngoài phạm vi đóng cửa vượt {level}.',
 pendingChip:'CHỜ {arrow} {level}',pendingLow:'Low',pendingHigh:'High',
 mssPendingTitle:'MSS chờ xác nhận (Inside Bar)',
 mssPendingDetail:'Close {close} đã vượt Major {which} {major} nhưng còn nằm trong phạm vi Inside Bar của nến mẹ {time}. Một Close {side} {level} ngoài phạm vi sẽ xác nhận MSS. Cấu trúc chính giữ nguyên.',
 mssMovedTitle:'MSS chờ xác nhận: mức xác nhận dời',
 mssMovedDetail:'Một phạm vi Inside Bar xa hơn (nến mẹ {time}) đã dời mức xác nhận từ {from} sang {level}. Một Close {side} {level} ngoài phạm vi sẽ xác nhận MSS. Major {which} {major} và cấu trúc chính giữ nguyên.',
 mssCancelTitle:'Hủy MSS chờ xác nhận',
 mssCancelRange:'Phạm vi Inside Bar bị phá về phía ngược lại. Major {which} {major} vẫn hiệu lực.',
 mssCancelMajor:'Major {which} {major} không còn là mức đang hiệu lực.',
 sideBelow:'thấp hơn',sideAbove:'cao hơn',
 mssGatedDetail:'Xác nhận sau Inside Bar: một nến ngoài phạm vi đã đóng cửa {side} biên nến mẹ {level} (Major gốc {major}, chờ từ {since}).'
});
// Feedback 5 F4: New York clock and the sessions indicator.
Object.assign(UI.en,{
 zoneUnknown:'time zone unknown',zoneShort:'no time zone',srcZone:'Time zone of the data',zoneRow:'Time zone of this file',zoneNone:'Not set',
 zoneNote:'This file states no time zone, so its times are shown as written. Name the zone it was written in to see New York time and sessions. New York means that the written clock is New York wall time.',
 gSessions:'Sessions',lySessions:'Session highs and lows',sessColor:'Line colour',
 sess_asia:'Asia',sess_london:'London',sess_nyam:'NY AM',sess_nypm:'NY PM',
 sessRow_asia:'Asia · 20:00-00:00',sessRow_london:'London · 02:00-05:00',sessRow_nyam:'New York AM · 09:30-11:00',sessRow_nypm:'New York PM · 13:30-16:00',
 sessDays:'Days shown',sessLabels:'Names on the lines',sessStop:'End a line when the same session starts again',sessReset:'Default sessions',
 sessNote:'New York time. A line starts at the candle that made the high or the low and ends at the first closed candle that touches it after the session.',
 sessWhy_tf:'Not drawn: the indicator works on timeframes up to H4.',sessWhy_zone:'Not drawn: the time zone of this file is unknown. Set it under Data source & instrument.',
 sessWhy_base:'Not drawn: exact session boundaries need candles of 30 minutes or less that divide half an hour.',
 sessWhy_loading:'Loading M15 candles of this instrument.',sessWhy_failed:'M15 candles of this instrument are not available now; trying again.',
 sessWhy_late:'The M15 candles are not up to date; trying again. The last good ones are shown.',sessWhy_short:'The M15 history of this instrument does not reach back far enough for every session.'
});
Object.assign(UI.vi,{
 zoneUnknown:'chưa rõ múi giờ',zoneShort:'chưa rõ múi',srcZone:'Múi giờ của dữ liệu',zoneRow:'Múi giờ của file này',zoneNone:'Chưa đặt',
 zoneNote:'File này không ghi múi giờ nên giờ được hiển thị đúng như trong file. Hãy chọn múi giờ của file để xem giờ New York và các phiên. New York nghĩa là giờ ghi trong file chính là giờ New York.',
 gSessions:'Phiên giao dịch',lySessions:'Đỉnh và đáy của phiên',sessColor:'Màu đường',
 sess_asia:'Á',sess_london:'London',sess_nyam:'NY sáng',sess_nypm:'NY chiều',
 sessRow_asia:'Phiên Á · 20:00-00:00',sessRow_london:'London · 02:00-05:00',sessRow_nyam:'New York sáng · 09:30-11:00',sessRow_nypm:'New York chiều · 13:30-16:00',
 sessDays:'Số ngày hiển thị',sessLabels:'Tên trên đường',sessStop:'Kết thúc đường khi cùng phiên đó bắt đầu lại',sessReset:'Phiên mặc định',
 sessNote:'Theo giờ New York. Đường bắt đầu tại nến tạo đỉnh hoặc đáy và kết thúc tại nến đã đóng đầu tiên chạm vào mức đó sau khi phiên kết thúc.',
 sessWhy_tf:'Không vẽ: chỉ báo hoạt động trên khung thời gian tới H4.',sessWhy_zone:'Không vẽ: chưa rõ múi giờ của file này. Hãy đặt trong mục Nguồn dữ liệu & mã.',
 sessWhy_base:'Không vẽ: ranh giới phiên chính xác cần nến từ 30 phút trở xuống và chia hết nửa giờ.',
 sessWhy_loading:'Đang tải nến M15 của mã này.',sessWhy_failed:'Hiện chưa lấy được nến M15 của mã này; đang thử lại.',
 sessWhy_late:'Nến M15 chưa cập nhật; đang thử lại. Đang hiển thị dữ liệu tốt gần nhất.',sessWhy_short:'Lịch sử M15 của mã này không đủ xa cho mọi phiên.'
});
const KIND={
 en:{major_established:'MAIN · ESTABLISHED',major_continuation:'MAIN · CONTINUATION',major_reversal:'MSS · S+ STRONG',major_updated:'MAIN · LEVELS UPDATED',internal_established:'INTERNAL · IDENTIFIED',internal_reversal:'INTERNAL · REVERSAL',internal_confirmed:'INTERNAL · CONFIRMED',mss_weak:'MSS · C WEAK',cisd:'CISD · B EARLY',start:'REPLAY STARTED',inside:'INSIDE BAR',breakout:'MOTHER RANGE BREAK',swing:'LOCAL SWING',replace:'SWING REPLACEMENT',pair:'OPPOSITE SWING',classification:'STRUCTURE',trend:'TREND CHANGE',mss_pending:'MSS · PENDING',mss_cancelled:'MSS · PENDING CANCELLED'},
 vi:{major_established:'CHÍNH · KHỞI TẠO',major_continuation:'CHÍNH · TIẾP DIỄN',major_reversal:'MSS · S+ MẠNH',major_updated:'CHÍNH · MAJOR CẬP NHẬT',internal_established:'PHỤ · NHẬN DIỆN',internal_reversal:'PHỤ · ĐẢO CHIỀU',internal_confirmed:'PHỤ · XÁC NHẬN',mss_weak:'MSS · C YẾU',cisd:'CISD · B SỚM',start:'KHỞI TẠO',inside:'INSIDE BAR',breakout:'PHÁ BIÊN',swing:'SWING CỤC BỘ',replace:'DỜI SWING',pair:'XÁC NHẬN CẶP',classification:'CẤU TRÚC',trend:'ĐỔI XU HƯỚNG',mss_pending:'MSS · CHỜ XÁC NHẬN',mss_cancelled:'MSS · HỦY CHỜ'}
};
function text(key,lang='en',params={}){
 let tmpl=(UI[lang]||UI.en)[key]??UI.en[key]??key;
 return tmpl.replace(/\{([a-zA-Z][a-zA-Z0-9_]*)\}/g,(_,k)=>String(params[k]??''));
}
function fmt(num){return Number(num).toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:6});}
function dir(d){return d==='up'?'UP':d==='down'?'DOWN':'UNKNOWN';}
function eventLabel(kind,lang='en'){return (KIND[lang]||KIND.en)[kind]||'EVENT';}
// REV2: FVG strength supports (never replaces) the S+/C/B label.
// VI text comes from the engine audit; only EN appends the note here.
// opts.primary (hero / rail): the raw FVG sentence is dropped; only a projected-eligible FVG may be shown on a primary surface (Feedback 2).
function eventText(e,lang='en',opts={}){
 const t=baseEventText(e,lang,opts),f=e.data?.fvg;
 if(opts.primary){
  if(lang==='vi'&&f){ // the engine appended exactly this sentence to the VI audit detail (advanced_engine.js log())
   const sfx=` FVG ${f.direction==='up'?'↑':'↓'} ${f.strength==='strong'?'mạnh':'yếu'} (nến thứ 3 đóng tại ${f.at}) bổ trợ độ mạnh đảo chiều.`;
   if(t.detail.endsWith(sfx))return {title:t.title,detail:t.detail.slice(0,-sfx.length)};
  }
  return t;
 }
 if(lang==='vi'||!f)return t;
 return {title:t.title,detail:t.detail+` ${f.strength==='strong'?'Strong':'Weak'} FVG ${f.direction==='up'?'↑':'↓'} (3rd candle closed at ${f.at}) supports the reversal strength.`};
}
// Feedback 3 helpers. Numbers keep the precision of the source data (no forced 2 decimals); percentages keep the precision needed so a
// rounded delta never lands on a bound it did not reach.
const num=v=>v==null?'-':Number(v).toLocaleString('en-US',{maximumFractionDigits:8});
const pctPlain=v=>String(Number((v*100).toPrecision(12)));
function pctDelta(v,bounds){
 let t=String(Number((v*100).toFixed(2)));
 if(bounds.some(b=>v!==b&&pctPlain(b)===t))t=String(Number((v*100).toFixed(6)));
 return t;
}
const stamp=(opts,i)=>opts&&opts.timeOf&&Number.isInteger(i)?opts.timeOf(i):Number.isInteger(i)?'#'+i:'-';
const PB_KEY={accepted:'pbAccepted',pullback_too_small:'pbSmall',pullback_too_deep:'pbDeep',not_a_staircase:'pbFlat',not_enough_swings:'pbFew'};
/** One localized line for external.pullback (engine v7.2 `pullback`): delta, the allowed range and the level that became the opposing Major. */
function pullbackText(pb,lang='en',opts={}){
 if(!pb||!PB_KEY[pb.verdict])return '';
 const lv=pb[pb.selected]||pb.level1;
 return text(PB_KEY[pb.verdict],lang,{delta:pb.delta===null||pb.delta===undefined?'':pctDelta(pb.delta,[pb.min,pb.max]),min:pctPlain(pb.min),max:pctPlain(pb.max),
  price:num(lv&&lv.price),time:stamp(opts,lv&&lv.index)});
}
function pullbackTip(pb,lang='en'){return pb&&pb.delta!==null&&pb.delta!==undefined?text('pbTip',lang,{x1:num(pb.x1),y:num(pb.y),x2:num(pb.x2)}):'';}
/** mss_pending / mss_cancelled in both languages (never parsed from the engine's Vietnamese audit text). */
function pendingText(e,lang,opts){
 const d=e.data||{},down=d.direction==='down',which=text(down?'pendingLow':'pendingHigh',lang);
 if(e.kind==='mss_pending'){
  const moved=d.movedFrom!==null&&d.movedFrom!==undefined,side=text(down?'sideBelow':'sideAbove',lang);
  // The first event of a pending MSS has movedFrom null; a later one moves the confirm level further from the Major (spec A5).
  return moved?{title:text('mssMovedTitle',lang),detail:text('mssMovedDetail',lang,{time:stamp(opts,d.motherIndex),from:num(d.movedFrom),level:num(d.confirmLevel),side,which,major:num(d.majorLevel)})}:
   {title:text('mssPendingTitle',lang),detail:text('mssPendingDetail',lang,{close:num(d.close),which,major:num(d.majorLevel),time:stamp(opts,d.motherIndex),side,level:num(d.confirmLevel)})};
 }
 if(e.kind==='mss_cancelled')return {title:text('mssCancelTitle',lang),
  detail:text(d.reason==='range_broken_opposite'?'mssCancelRange':'mssCancelMajor',lang,{which,major:num(d.majorLevel)})};
 return null;
}
function baseEventText(e,lang='en',opts={}){
 const pend=pendingText(e,lang,opts);if(pend)return pend;
 if(lang==='vi')return {title:e.title,detail:e.detail};
 const d=e.data||{}, price=x=>x==null?'pending':fmt(x),up=d.direction==='up',direction=dir(d.direction);
 switch(e.kind){
 case 'start':return {title:'Replay initialized',detail:'The first candle has closed. Three candles are required to identify the first local swing.'};
 case 'inside':return d.phase==='continue'?
  {title:'Inside bar continues',detail:`Original mother range at ${d.motherTime}: ${price(d.low)}–${price(d.high)} remains active.`}:
  {title:'Inside bar detected',detail:`Candle ${d.candleTime} is within the ${d.motherTime} mother range [${price(d.low)}, ${price(d.high)}].`};
 case 'breakout':return {title:`Mother range broken ${d.direction==='up'?'↑':d.direction==='down'?'↓':'↕'}`,detail:`Candle ${d.candleTime} crossed the ${d.direction==='up'?'upper':d.direction==='down'?'lower':'upper and lower'} boundary of the ${d.motherTime} mother candle. Previously rejected swings stay invalid.`};
 case 'swing':return {title:`Local Swing ${d.type==='SH'?'High':'Low'} · ${d.pivotTime}`,detail:`Price ${price(d.price)}; ${d.isbBreakTime?`known when the ${d.isbBreakTime} candle broke the inside-bar range of the ${d.pivotTime} mother candle.`:`known when the ${d.confirmationTime} candle closed.`} ${d.status==='inside_rejected'?`REJECTED: the pivot lies inside the ${d.motherTime} mother range.`:d.status==='isb_rejected'?'REJECTED: the inside-bar breakout went beyond this extreme.':d.status==='ambiguous'?'AMBIGUOUS: the same bar qualifies as SH and SL; OHLC does not reveal intrabar order.':'Inside-bar filter passed; checking SH/SL alternation.'}`};
 case 'replace':return d.action==='ignore'?
  {title:`Skipped same-type ${d.type}`,detail:`No eligible ${d.type==='SH'?'Swing Low':'Swing High'} since the ${d.type} at ${d.previousTime}; the ${d.newTime} ${d.type} is not a structural ${d.type==='SH'?'top':'bottom'}.`}:
  {title:`Moved ${d.type} to new point`,detail:`The ${d.previousTime} pivot was replaced by the ${d.newTime} pivot with a more extreme ${d.type==='SH'?'high':'low'}, before an eligible opposing swing.`};
 case 'pair':return {title:`Alternation ${d.previousType} → ${d.oppositeType}`,detail:`${d.oppositeType} at ${d.oppositeTime} confirmed after ${d.previousType} at ${d.previousTime}.`};
 case 'classification':return {title:`Classified ${d.classification} · ${d.pivotTime}`,detail:`${d.type} ${price(d.price)} compared against ${price(d.previousPrice)} at ${d.previousTime}.`};
 case 'trend':return {title:d.direction==='up'?'UP structure confirmed':d.direction==='down'?'DOWN structure confirmed':'Structure returned to UNKNOWN',detail:d.direction==='up'?'Latest accepted pivots satisfy HH + HL.':d.direction==='down'?'Latest accepted pivots satisfy LH + LL.':'The latest pivot pairs are not aligned; do not infer a sideways market.'};
 case 'major_established':return {title:`Main ${direction} structure established`,detail:`Major High ${price(d.majorHigh)}; Major Low ${price(d.majorLow)}. Based on accepted alternating swings and HH+HL / LH+LL.`};
 case 'major_continuation':return {title:`Main ${direction} continuation`,detail:`Close ${price(d.close)} crossed ${up?'above Major High':'below Major Low'} ${price(d.brokenLevel)}. Waiting for an eligible new swing before updating the Major pair.`};
 case 'major_reversal':return {title:`S+ · Strong MSS: Main shifts to ${direction}`,detail:d.confirmation==='inside_bar_breakout'?
  `Close ${price(d.close)}. ${text('mssGatedDetail','en',{side:text(up?'sideAbove':'sideBelow','en'),level:num(d.brokenLevel),major:num(d.majorLevel),since:stamp(opts,d.pendingSince)})} Opposite Major retained at ${price(d.retainedLevel)}; new pivot waits for an eligible swing.`:
  `Close ${price(d.close)} ${up?'exceeds Major High':'breaks below Major Low'} ${price(d.brokenLevel)} (tolerance 0). Opposite Major retained at ${price(d.retainedLevel)}; new pivot waits for an eligible swing.`};
 case 'mss_weak':return {title:'C · Weak MSS attempt (wick only)',detail:`Wick ${price(d.wick)} crossed ${up?'Major High':'Major Low'} ${price(d.brokenLevel)}, but the candle body closed back inside at ${price(d.close)}. Main ${dir(d.mainTrend)} is unchanged.`};
 case 'cisd':return {title:'B · CISD (early delivery shift)',detail:`Close ${price(d.close)} crossed the first Open ${price(d.referenceOpen)} of the last ${d.mainTrend==='down'?'bearish':'bullish'} candle cluster (bar ${d.referenceStartIndex}). Main ${dir(d.mainTrend)} is NOT reversed.`};
 case 'major_updated':return {title:'Major High / Low updated',detail:`Major High ${price(d.majorHigh)}; Major Low ${price(d.majorLow)}. ${d.selection==='confirmed_swing_outside_major'?`A confirmed swing outside the previous ${up?'Major High':'Major Low'} ${price(d.previousEdge)} becomes the new edge; the opposite Major is taken from the swings before it.`:'Levels use accepted swings of the confirmed wave.'} ${pullbackText(d.pullback,'en',opts)}`.trim()};
 case 'internal_established':return {title:`Internal ${direction} structure identified`,detail:`Accepted internal pivots satisfy ${up?'HH + HL':'LH + LL'} inside the Major range; main trend is unchanged.`};
 case 'internal_reversal':return {title:`Internal reversal to ${direction} · pending`,detail:`Close ${price(d.close)} crossed ${up?'Internal SH':'Internal SL'} ${price(d.brokenLevel)}. Main ${dir(d.majorDirection)} is unchanged; waiting for ${up?'HH + HL':'LH + LL'} confirmation.`};
 case 'internal_confirmed':return {title:`Internal ${direction} structure confirmed`,detail:'An eligible sequence of internal pivots confirms HH + HL or LH + LL in the new direction.'};
 default:return {title:'Structural event',detail:`Event recorded at closed candle ${e.at}. See the event audit for technical details.`};
 }
}
function serverError(error,lang='en'){
 const code=error?.payload?.code;
 const known={NEEDS_MAPPING:'errorMapping',DATE_ORDER_REQUIRED:'errorDate',INVALID_OHLC:'errorOHLC',INVALID_TIMESTAMPS:'errorTimes',TOO_LARGE:'errorLarge',TOO_MANY_ROWS:'errorLarge',UNSUPPORTED:'errorUnsupported'};
 const row=/dòng dữ liệu (\d+)/.exec(error?.message||'');   // the server message is Vietnamese; its row number helps in both languages
 if(lang==='en')return text(known[code]||'errorGeneral','en')+(row?` Data row ${row[1]}.`:'')+(code?` [${code}]`:'');
 return error?.message||text(known[code]||'errorGeneral','vi');
}
return {UI,KIND,text,eventLabel,eventText,serverError,pullbackText,pullbackTip,num,pctPlain};
});

