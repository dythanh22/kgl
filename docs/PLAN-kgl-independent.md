# Kế hoạch hoàn thiện KGL thành công cụ độc lập

**Ngày lập 03/12/2026. Đã rà soát để bắt đầu M0; các mốc triển khai chưa được nghiệm thu.** Đối chiếu trên working tree hiện tại, gồm các thay đổi launcher sau báo cáo 27/11. Kế hoạch này dành cho KGL. Quyết định chuyển Qwen sang repo riêng được đưa ra sau khi chứng minh ứng dụng dùng được KGL từ bản cài.

## Đích nghiệm thu

Từ một thư mục ngoài checkout, người dùng cài wheel KGL, kết nối notebook, chạy tác vụ, biết kết quả hoặc trạng thái chưa xác định, rồi dừng đúng tài nguyên bằng CLI hoặc API Python đã ghi tài liệu. Hai ứng dụng kiểm chứng là Qwen, cần quản lý worker suy luận, và SAM3, có máy chủ HTTP riêng. Người tích hợp đọc được cách làm trong tài liệu công khai mà không phải tìm trong mã CLI. KGL cơ sở tiếp tục dùng thư viện chuẩn trên máy trạm. SDK quản lý GPU, GTK, thư viện ML và trọng số có yêu cầu cài đặt riêng theo thành phần sử dụng. [Cấu hình phân phối](../pyproject.toml) · [Kiến trúc hiện hành](ARCHITECTURE.md)

Các điều kiện đo được của đích này:

- KGL chạy ngoài checkout. Đường dẫn tương đối do người dùng truyền vẫn tính từ cwd; lõi không tự dò thư mục của repo để tìm dữ liệu ứng dụng.
- Ứng dụng chỉ import tên có trong `kgl.__all__` hoặc module đã công bố. Một bài test chặn import `kgl.cli.*` và các module nội bộ từ mã ứng dụng.
- Dữ liệu điều khiển do KGL cung cấp cho ứng dụng có schema được ghi tài liệu và test. Với `exec`, stdout/stderr do chương trình người dùng in ra vẫn được chuyển nguyên vẹn.
- Mỗi lỗi ứng dụng cần phân nhánh có mã ổn định. Không phân loại lỗi bằng câu chữ.
- Wheel có phiên bản, changelog và chính sách tương thích để ứng dụng ghim được phạm vi phiên bản.

## Những gì đã có và khoảng trống

| Bằng chứng trong checkout | Hệ quả cho kế hoạch |
|---|---|
| Gói đã xuất Settings, SessionStore, Runtime, upload/download, infer_chat và KglError. CI có Python 3.10/3.12. Wheel smoke cài vào thư mục tạm, khởi động echo và gọi infer qua CLI với Fake Jupyter. [API](../src/kgl/__init__.py) · [Wheel smoke](../tests/wheel_smoke.py) · [CI](../.github/workflows/package.yml) | Dùng lại các điểm vào và bài kiểm hiện có. Bổ sung đường gọi từ ứng dụng Python và đường HTTP nhị phân chạy từ bản cài. |
| Qwen dựng argv, gọi build_parser, import start_worker của CLI và quản lý việc lưu session khi stop. CLI và launcher xử lý kết quả stop theo hai cách khác nhau. [CLI serve](../src/kgl/cli/commands/serve.py) · [Qwen.prepare và Qwen.stop](../examples/qwen35b-llama/launch.py) | Đưa quy tắc ghi nhận instance, ready và stop đã xác nhận vào cùng một thao tác có thể gọi từ Python. Giữ ngữ nghĩa stop hiện hành của từng điểm vào cho đến khi có test và quyết định tương thích rõ ràng. |
| Ngoài import, Qwen còn phụ thuộc hợp đồng CLI chưa công bố. `ready.py` gửi mã nguồn qua `kgl exec` rồi đọc token `ok:`/`err:` ở dòng cuối stdout, sau đó parse JSON của `kgl serve status`. `proxy.py` nhận diện proxy qua argv chính xác `-m kgl serve proxy --static` và đường dẫn `parents[1]/chat-demo`. [ready.py](../examples/qwen35b-llama/ready.py) · [proxy.py](../examples/qwen35b-llama/proxy.py) | Phạm vi rà ở M0 gồm cả subprocess, đầu ra CLI, mã thoát, argv và đường dẫn, không chỉ import. Việc giảm số subprocess và số lần mở Runtime cũng là ứng viên tối ưu ở M3. |
| `kgl.desktop` nằm trong wheel nhưng chứa tri thức riêng của Qwen. `ERROR_CODES`/`PHASES` có `checksum`, `build_verify`, `wrong_gpu`, `input`, `build`, `proxy`. Adapter Kaggle ghi cứng thông báo "GPU T4 x 2". Module dùng `fcntl`. [Launcher](../src/kgl/desktop/launcher.py) · [Adapter](../src/kgl/desktop/kaggle.py) | Cần quyết định D1 trước M1: đâu là API GPU chung, đâu là logic của ứng dụng. |
| ServeManager đã kiểm cấu hình, gọi callback ngay sau start và chỉ thử cleanup worker mới tạo khi chờ ready lỗi. SessionStore kiểm revision. [ServeManager](../src/kgl/client/serve_manager.py) · [Test ghi đồng thời](../tests/test_session_updates.py) | Tận dụng logic hiện có. Một hàm chỉ trả kết quả cuối cùng sẽ làm mất thời điểm launcher cần ghi quyền sở hữu trước khi chờ nạp model. |
| Snippet start so argv nguyên văn, gồm cả `--request-bytes` lấy từ env local. Snippet stop trả `stopped: true, pid: null` khi không có tiến trình. Khi thiếu instance, stop vẫn kiểm tiến trình trong workdir rồi mới dừng process group tương ứng. Snippet start kiểm trường `protocol=2` trong metadata `serve.json` khi tái dùng. [serve_start](../src/kgl/remote/snippets/serve_start.py) · [serve_stop](../src/kgl/remote/snippets/serve_stop.py) | Hai lần `serve start` với giới hạn khác nhau sẽ xung đột. Khi stop thành công, client đã phân biệt được PID cụ thể với `pid: null`; kết quả thứ hai chỉ xác nhận không tìm thấy tiến trình được quản lý theo metadata. Kiểm cả trường hợp PID tái sử dụng. [Kiểm identity](../src/kgl/remote/snippets/process.py) |
| SAM3 dùng Uvicorn, đường /readyz, API ứng dụng và kgl forward. Forward có hai đường truyền tùy kích thước body. Uvicorn được khởi động bằng `kgl exec --shell nohup` và dừng bằng tay sau khi kiểm `api.pid`. Forward đặt timeout 100 giây cho `rt.call`, socket HTTP trong VM là 90 giây; upload/download body lớn và cleanup là các thao tác riêng. [Snippet forward](../src/kgl/remote/snippets/forward.py) [SAM3](../examples/sam3-service/README.md) · [Hướng dẫn trên Kaggle](../examples/serving-sam3-on-kaggle.md) · [Forward](../src/kgl/proxy/forward.py) | CLI là giao diện công khai đủ dùng cho luồng này. Dùng dịch vụ HTTP nhỏ làm đối chứng offline cho môi trường không có checkpoint. Chủ sở hữu vòng đời dịch vụ VM và thời gian chờ của forward thuộc quyết định D2. |
| Preset và build SM75 ở phía Qwen. Core còn có ước lượng bộ nhớ theo kiến trúc GGUF cụ thể. Proxy Qwen tìm Web Chat theo đường dẫn tương đối trong checkout. `read_preset` của lõi tìm tên ngắn trong `examples/*/` theo cwd. [Preset](../examples/qwen35b-llama/qwen3.8-35b-a3b.json) · [Ước lượng GGUF](../src/kgl/vm/llama_tools.py) · [Đọc preset](../src/kgl/client/model_fetch.py) · [Proxy Qwen](../examples/qwen35b-llama/proxy.py) | Phân biệt hỗ trợ kiến trúc model của backend với cấu hình sản phẩm. Giữ ước lượng đang dùng và kiểm kết quả với kiến trúc chưa biết. Đường dẫn tới UI là trách nhiệm của ứng dụng. Preset là hợp đồng ngầm giữa lõi và ứng dụng, cần có phiên bản (D4). |
| Báo cáo M4 đo 172,26 giây ready lạnh, gồm 147,01 giây kiểm GGUF. Cache checksum hiện chỉ có tác dụng trong cùng VM. Ba memo trên VM B có TTFT trung vị 2,19 giây. Lỗi cấp máy gần đây xảy ra trước bước này. [M4](reports/2026-11-25-qwen-m4.md) · [Adapter Kaggle hiện tại](../src/kgl/desktop/kaggle.py) | Ghi riêng thời gian Kaggle, I/O trọng số, runtime và proxy. Các số lịch sử là mốc tham khảo cho đúng cấu hình. Kiểm GGUF lạnh chiếm khoảng 85% thời gian ready nên là chặng cần xét đầu tiên ở M3. Điểm nội dung 12/16 thuộc tiêu chí phát hành Qwen. |
| Test lõi import từ `examples/`: `test_desktop`, `test_qwen_*`, `test_files_and_serving`. CI chạy `examples/agent`. ARCHITECTURE ghi example chỉ dùng API công khai, nhưng `launch.py` import từ CLI, client, desktop và runtime nội bộ. `test_files_and_serving` dùng tài nguyên Web Chat theo đường dẫn checkout. Version khai ở `pyproject.toml` và `__init__.py`, chưa có changelog. | Khi tách repo phải tách theo test. Phải sửa tài liệu cho khớp mã ngay ở M0. Chính sách phát hành thuộc D5. |

## Quyết định cần chốt trước M1

Các lựa chọn dưới đây là cơ sở triển khai. M0 ghi người gọi và test tương ứng; nếu fixture bác bỏ giả định thì cập nhật quyết định trước khi đổi hành vi công khai.

| # | Câu hỏi | Quyết định và tiêu chí |
|---|---|---|
| D1 | Ai sở hữu `kgl.desktop`? | KGL sở hữu adapter SDK tùy chọn và an toàn cấp/thu hồi theo operation/session ID. Giữ khóa và bản ghi ownership cần cho các thao tác đó. Qwen sở hữu thứ tự pha input/build/worker/proxy, kiểm hai T4, mã lỗi ứng dụng, giao diện và điều phối riêng. Giữ đường cài và record schema 1 đọc được trong giai đoạn chuyển. M1 công bố đúng các thao tác Kaggle mà ứng dụng dùng; M2 kiểm tạo/hủy bằng workload giả không có preset Qwen, cùng khôi phục một record Qwen cũ bằng launcher. Không thêm cơ chế plugin để đăng ký pha. |
| D2 | Ai quản lý dịch vụ SAM3? | SAM3 khởi động, đối chiếu PID/identity và dừng Uvicorn; KGL phụ trách exec/files/forward. Giữ `KGL_REQUEST_BYTES` hiện có. Ở M2 thêm tùy chọn timeout cho forward khi cần chạy yêu cầu lâu, ghi rõ phạm vi timeout runtime và socket upstream, truyền giá trị xuống VM và giữ mặc định 100/90 giây. Test một upstream chậm ở cả hai phía ngưỡng; timeout sau gửi không tự phát lại POST. |
| D3 | Dùng Python hay CLI? | Python cho start/health/stop, sự kiện đã ghi nhận instance và kết quả có cấu trúc của lệnh chuẩn bị mà Qwen cần. Giữ CLI cho connect qua stdin và status JSON. Forward và proxy là tiến trình phục vụ dài hạn; kiểm readiness qua HTTP, giữ stdout/stderr và mã thoát tương thích. Log phiên, stdout của mã người dùng và luồng SSE giữ định dạng riêng. |
| D4 | Preset và manifest tương thích thế nào? | Dùng đường dẫn preset tường minh, chấp nhận tương đối và tuyệt đối. Giữ cách tìm `NAME.json` tại cwd như đã ghi trong README; loại riêng fallback dò `examples/*/` ở bản minor có ghi hướng di trú sang đường dẫn. Preset/manifest cũ chưa có schema là v1; kiểm đúng artifact ở bên đọc, từ chối phiên bản lạ trước start. Chỉ thêm trường phiên bản khi cần phân biệt ngữ nghĩa. Không viết lại dataset build đã ghim. |
| D5 | Phát hành thế nào? | Wheel ứng viên local là kênh nghiệm thu; M4 bàn giao wheel có version và SHA-256 để app có thể ghim. Công bố lên registry/release là quyết định phân phối riêng. Dùng một nguồn version và kiểm wheel metadata, `kgl --version` cùng `kgl.__version__`. Trong dòng 0.x, thay đổi phá hợp đồng lên minor, ghi hướng di trú trong changelog; test hành vi public và khả năng đọc fixture cũ. Chốt dải version của ứng dụng sau khi có bản thực tế. |
| D6 | Nền tảng hỗ trợ? | Đợt này nghiệm thu host Linux với Python ≥3.10 (CI lõi 3.10/3.12), extra SDK trên Python ≥3.11, GTK với Python hệ thống trên Linux và VM Kaggle Linux. macOS/Windows chưa xác minh. Tách kết quả wheel cơ sở khỏi extra SDK và GTK có display. |

## M0 · Chốt hợp đồng theo tác vụ và ghi đường cơ sở

Mốc đối chiếu hiện tại là HEAD `df8ac39` kèm working tree đã sửa. Ghi HEAD, diff và SHA-256 của file nguồn chưa tracked có liên quan vào hồ sơ baseline để có thể tái lập. Tên nhánh riêng lẻ không nhận diện được thay đổi chưa commit. Chỉ commit khi có đồng thuận; vẫn tiến hành được M0 với snapshot đã định danh.

Lập bảng người gọi, điểm vào, đầu vào, kết quả, mã lỗi, điều kiện retry và tài nguyên phải dọn. Dùng README cho hành trình người mới và ARCHITECTURE cho quy ước dành cho người tích hợp. Rà từng import thực tế của launch.py, ready.py, proxy.py, gtk_desktop.py cùng việc chúng đọc hoặc cập nhật trạng thái. Rà cả các lần gọi `kgl` qua subprocess, đầu ra được parse, argv được nhận diện, đường dẫn tương đối và biến môi trường (`KGL_HOME`, `KGL_WORKDIR`, `KGL_REQUEST_BYTES`, `KGL_PROXY_KEY`). Mỗi phụ thuộc được gán một cách xử lý cụ thể: giữ API đã công bố, dùng CLI hiện có, bổ sung API ở M1 hoặc giữ logic riêng của app. Chỉ cam kết bề mặt mà KGL sẽ kiểm tra tương thích. Sửa câu trong ARCHITECTURE về việc example chỉ dùng API công khai cho khớp hiện trạng. [README](../README.md) · [Chuẩn bị Qwen](../examples/qwen35b-llama/ready.py)

| Tác vụ | Hợp đồng cần chốt |
|---|---|
| Kết nối, exec, files, ngắt kết nối | Dùng stdin cho URL nhạy cảm, nêu rõ vòng đời Runtime, timeout, mã thoát, toàn vẹn file, trường hợp lệnh có thể đã chạy khi mất kết nối. Exec gọi từ ứng dụng cần kết quả có cấu trúc (marker hoặc JSON) thay cho token tự đặt ở stdout. |
| Worker | Start trả định danh, tạo mới/dùng lại, trạng thái starting/ready và health khi có. Xác định thời điểm thông báo đã có instance, cách truy vấn lại, dừng theo identity và xử lý xung đột. Giữ `--request-bytes` là cấu hình thực thi của gateway. Hai lần start yêu cầu giới hạn khác nhau phải báo `config_conflict` và giữ nguyên worker. Env 32 MiB đặt riêng cho tiến trình `kgl forward` chỉ điều khiển forward; kiểm worker cũ vẫn dùng lại được từ môi trường ban đầu. |
| HTTP và inference | Ghi rõ khi dùng forward cho dịch vụ riêng, khi dùng serve proxy cho worker KGL, hành vi busy, SSE bị ngắt, xác thực, giới hạn byte, thời gian chờ mỗi request và ai dừng máy chủ VM. |
| GPU tùy chọn | Attach/detach, tạo/hủy phiên và đọc log là các thao tác riêng. Phân biệt quyền sở hữu VM, worker và proxy. Giữ tách biệt CLI cơ sở với SDK Python ≥3.11 của extra desktop. Áp dụng ranh giới của D1. |
| Lỗi | Bảng mã lỗi ổn định, ví dụ `session_changed`, `instance_mismatch`, `config_conflict`, `checksum_mismatch`, `outcome_unknown`, `kernel_busy`, `timeout`. Mỗi mã có lớp lỗi, mã thoát CLI, cờ "có thể đã chạy" và bước kiểm tra tiếp theo. |

**Đạt M0** khi có:

- ví dụ tối thiểu cho Qwen và SAM3 với các điểm vào dự kiến;
- danh sách điểm thiếu gắn với người gọi thật;
- ma trận bề mặt D3 và bảng mã lỗi;
- D1–D6 đã ghi quyết định;
- kết quả chạy ban đầu của wheel smoke và test liên quan trên revision đã chốt.

Lấy số đo đối chứng offline trước khi thay đổi đường chạy. Không gộp thời gian chờ GPU vào độ trễ KGL.

## M1 · Một hợp đồng vòng đời worker cho CLI và Python

1. Tại thao tác start hiện có, chuyển đầu vào nghiệp vụ từ argparse.Namespace sang tham số hoặc kiểu dữ liệu công khai có tài liệu. Chuyển cả phần giải preset/manifest đang dùng thuộc tính parser, bao gồm `prepare_llama(rt, a, …)`. CLI chuyển cờ thành đầu vào này. Tái sử dụng ServeManager và quy tắc backend; giữ callback ghi nhận sớm, chế độ không chờ và cấu hình cũ. Hình dạng tham khảo, chốt khi làm lát cắt đầu: `start(rt, store, session, request, *, on_start=None, progress=None) -> StartResult(instance, started, state, health)` và `stop(rt, store, session, *, instance) -> StopResult(status="stopped"|"absent"|"unconfirmed", detail)`.
2. Thống nhất cách biểu diễn kết quả start, health và stop. Lưu instance ngay khi tạo hoặc dùng lại, rồi cập nhật ready theo đúng revision. Tách kết quả “đã dừng”, “đã hết” và “chưa xác nhận được” ở nơi có đủ bằng chứng. Ở client, ánh xạ phản hồi stop hiện hành `stopped:true` có PID sang `stopped`, PID null sang `absent`. Yêu cầu instance cụ thể khi dừng qua API mới. Sai identity báo lỗi, còn mất phản hồi sau gửi là `unconfirmed`; cả hai giữ bằng chứng đối soát. Khi chưa xác nhận, giữ thông tin cần đối soát. Ghi tài liệu tương thích cho đường stop cũ thiếu instance. Snippet được wheel gửi lúc gọi; metadata tiến trình và HTTP gateway có vòng đời riêng. Đổi kết quả public ở client như trên giữ được worker protocol 2. Chỉ đổi phiên bản metadata/HTTP khi chính hợp đồng đó đổi không tương thích. Nếu gặp metadata không hỗ trợ, giữ nguyên worker, hướng dẫn dùng phiên bản tương thích để kiểm identity và dừng có xác nhận.
3. Đưa mã lỗi ổn định vào KglError, mặc định `None` để lớp hiện có vẫn tương thích. Lỗi phía VM trả mã qua marker thay vì để client phân tích câu chữ của RuntimeError. Chuyển Qwen sang API đó. Thử cả tái dùng worker có sẵn và lỗi sau start nhưng trước khi proxy sẵn sàng. Công bố lỗi mà ứng dụng cần xử lý, ví dụ sai checksum hay sai instance, để giao diện phân loại được mà không phụ thuộc câu chữ. Gỡ các phép kiểm `"8001" in str(exc)` và `"SHA-256 mismatch for "` trong Qwen. [Chuẩn bị llama](../src/kgl/client/llama.py) · [Các kiểu lỗi](../src/kgl/core/errors.py)

**Đạt M1** khi cùng bộ fixture chạy qua CLI và Python cho kết quả nhất quán với echo, backend tùy biến và llama đã mock. Phạm vi phủ:

- start mới, dùng lại đúng cấu hình (gồm xung đột giữa hai lần start có giới hạn khác nhau và forward 32 MiB độc lập), xung đột, no-wait;
- callback hoặc save thất bại, cả lần save sau ready;
- kernel bận, timeout, stop nhầm instance, stop khi không còn tiến trình;
- thay đổi phiên từ tiến trình khác.

Lần lỗi chỉ dọn worker mới do thao tác đó tạo; khi dọn chưa xác nhận thì caller vẫn nhận được thông tin phục hồi. Qwen khởi động/dừng worker qua hợp đồng đã công bố và không còn import `kgl.cli.*`. Các cờ CLI, mã thoát, alias và session cũ tiếp tục qua test. [Test llama](../tests/test_llama.py) · [Test vòng đời và launcher](../tests/test_desktop.py) · [Test độ bền](../tests/test_reliability.py)

## M2 · Xác minh hai ứng dụng từ wheel và đường phục hồi

Mở rộng wheel smoke sẵn có. Chạy các tiến trình ứng dụng với cwd ngoài checkout, import KGL từ thư mục đã cài và kiểm đường dẫn module. Dùng KGL_HOME tạm riêng. Tài nguyên riêng của từng ứng dụng được cung cấp tường minh. Kiểm import bằng AST trên mã người gọi và test hành vi từ wheel trong cwd trống lẫn cwd chứa `examples/` mồi. Test cả preset là đường dẫn tương đối hợp lệ, preset cũ thiếu schema, tên ngắn chỉ có trong cây mồi, schema lạ và manifest cũ. Thử khi không có editable install hoặc PYTHONPATH trỏ về src. Giữ fixture và test runner của repo ở phía harness.

- **Qwen.** Từ thư mục ứng dụng riêng, chạy adapter thật của Qwen với Kaggle và llama giả cho những chặng cần GPU. Kiểm luồng connect → prepare → proxy → một lượt chat → dùng lại → stop. Gỡ phụ thuộc còn lại vào module nội bộ KGL hoặc đường dẫn repo cha. Phân biệt preset, GTK và Web Chat của ứng dụng với tài nguyên cần có trong wheel. Nhận diện proxy theo cách không phụ thuộc lệnh gọi là `python -m kgl` hay script `kgl`, và không phụ thuộc đường dẫn `chat-demo` tương đối. Khi bàn giao cổng, vẫn xác minh UID, identity/thời điểm tạo tiến trình, KGL_HOME, khóa proxy và readiness/instance; test thêm listener lạ và PID tái sử dụng. Dùng lại bài test tích hợp Qwen hiện có rồi bổ sung phần chạy từ bản cài.
- **SAM3.** Cài riêng wheel cơ sở, chạy một dịch vụ HTTP fixture qua forward bằng đúng cách client SAM3 dùng. Kiểm /readyz, request/response nhị phân dưới và trên ngưỡng chunk, mã lỗi upstream, vượt giới hạn byte, request vượt thời gian chờ đã cấu hình, mất kết nối rồi gửi lượt sau, dọn đúng tệp tạm của request khi VM còn truy cập được; khi VM mất liên lạc phải ghi nhận giới hạn cleanup. Dừng forward và xác nhận dịch vụ phía VM vẫn có thể dừng riêng theo công thức của D2. [Test forward](../tests/test_forward.py)
- **Khôi phục và quyền sở hữu.** Kiểm hai terminal dùng cùng store, session cũ thiếu trường, mất phản hồi trước/sau gửi, stream đứt giữa chừng. Kiểm nâng cấp wheel khi gateway bản cũ còn chạy. Với quản lý GPU tùy chọn, kiểm cấp chậm quá 5 phút, hủy đang chờ, create trả 504 khi chưa có ID, và cancel chưa xác nhận. Với 504 của create, giữ trạng thái cần đối soát, chặn cấp lặp ngoài ý muốn. Đối chiếu đường lỗi thực tế ở adapter và launcher. [Adapter](../src/kgl/desktop/kaggle.py) · [Launcher](../src/kgl/desktop/launcher.py)

**Đạt M2** khi người tích hợp làm được cả hai bài từ hướng dẫn công khai với KGL đã cài, chỉ dùng import được công bố, lệnh CLI hoặc HTTP đã ghi tài liệu. Wheel cơ sở chạy được khi máy trạm thiếu GTK, SDK Kaggle và thư viện ML. CI giữ ma trận hiện có, thêm một job Python 3.11+ cài extra desktop và kiểm hợp đồng SDK đã ghim ở chế độ offline, dùng fixture cho gọi mạng, và báo riêng ca offline, ca tùy chọn bị skip và ca cần GPU. Fixture SAM3 chứng minh đường truyền; kết quả phân đoạn ảnh thật cần bằng chứng riêng.

## M3 · Đo và tối ưu đúng phần KGL kiểm soát

| Phép đo | Đối chứng và tiêu chí quyết định |
|---|---|
| Khởi động CLI, connect, exec nhỏ, start lần đầu và dùng lại | Dùng cùng wheel/máy, fake Jupyter hoặc kernel local. Đếm lượt gọi remote, byte upload, thời gian tường. ServeManager hiện dựng và upload gateway trước khi gọi start; đo riêng chặng này ở lần dùng lại trước khi cân nhắc cache theo nội dung. |
| Chuẩn bị Qwen | Đo riêng từng chặng: kiểm input, khôi phục build, start, status. Đếm thực tế theo điểm vào: ready.py độc lập gọi hai exec, serve start và serve status; launcher thay serve start bằng callback Python. Đo số lần tạo Runtime/kết nối rồi mới thử dùng chung; giữ nguyên deadline, hủy và kiểm identity. |
| Kiểm GGUF lạnh | Chặng lớn nhất (147/172 giây). Đối chứng là SHA-256 đầy đủ trên VM lạnh và marker hiện hành chỉ cho input read-only trên VM ấm. Đo chi phí báo byte đã đọc; chỉ thử chồng lấp hash với restore nếu hai việc thực sự chạy đồng thời trên VM và I/O còn dư. Trước start vẫn phải xác minh digest; file sai hash hoặc thay đổi khi đọc phải thất bại. Kiểm kích thước đơn thuần không đạt tiêu chí toàn vẹn của đợt này. [Mã hash và cache](../src/kgl/vm/llama_tools.py) Lưu ý hash làm nóng page cache cho lần nạp model, nên phải đo tổng thời gian ready chứ không chỉ thời gian hash. |
| Chat JSON/SSE | Cùng model, prompt, sampling, cache và VM. So sánh gọi trực tiếp trên VM với qua proxy. Ghi TTFT tới nội dung, tổng thời gian, số token và trạng thái kết thúc. Đo cancel tới ready riêng với thời gian UI ngừng hiển thị. |
| Forward nhị phân | Cùng payload và cùng upstream. Đo hai phía ngưỡng chunk, request lẫn response, số byte và thời gian. Kiểm nguyên vẹn dữ liệu và tệp tạm sau gián đoạn. |
| GPU, build và nạp model | Ghi timestamp create, nhận URL, kết nối, kiểm hash lạnh/ấm, restore build, worker ready và proxy ready. Nếu Kaggle chỉ cung cấp trạng thái pending thì ghi khoảng chờ quan sát được. |

**Cách quyết định.** Trước mỗi thay đổi hiệu năng, ghi cấu hình, phiên bản, workload, cách lặp, số lần chạy và đại lượng cần cải thiện. Với phép thử offline ngắn, đề xuất ít nhất 5 lượt cho mỗi điều kiện, báo trung vị và khoảng min–max. Tách lượt lạnh/ấm. Chọn ngưỡng cải thiện có ý nghĩa sau khi biết dao động của baseline và trước khi sửa. Giữ thay đổi khi mức cải thiện vượt dao động, đạt ngưỡng đã chốt và các phép thử toàn vẹn, retry, ownership vẫn qua. Ưu tiên chặng chiếm tỷ trọng lớn nhất trong tổng thời gian. Nếu số đo chưa chỉ ra nút thắt đáng sửa, bàn giao baseline cùng kết luận đó. Phép đo live GPU dùng chung đợt với M4 để tiết kiệm quota. [Hướng dẫn đo đang có](TESTING.md) · [Benchmark context lịch sử](reports/2026-11-24-qwen-m3-5.md)

## M4 · Nghiệm thu bản ứng viên và quyết định tách repo

- Từ hướng dẫn cài sạch, chạy CLI cơ sở và chương trình Python mẫu. Kiểm upgrade với session cũ, gateway cũ đang chạy, dependency tùy chọn, CLI help và hướng dẫn phục hồi. Tài liệu phải trả lời được ba câu khi lỗi: thao tác có thể đã chạy chưa, tài nguyên nào còn thuộc quyền quản lý, và bước kiểm tra tiếp theo là gì.
- Đóng gói theo D5: version một nguồn, changelog, test hợp đồng API công khai, wheel ứng viên có tên phiên bản. Tài liệu tích hợp gồm ma trận bề mặt, bảng mã lỗi, schema preset và hợp đồng HTTP, đặt ở một vị trí để người tích hợp không phải đọc mã CLI.
- Khi chủ tài khoản duyệt ngân sách GPU, dùng wheel ứng viên thử Qwen thật trên 2×T4: cấp hoặc gắn phiên, kiểm alias/context/devices, chat JSON/SSE, dùng lại, đóng/mở launcher và thu hồi đúng tài nguyên. Thử SAM3 với checkpoint sẵn có: /readyz và một dự đoán qua forward; ghi riêng kết quả dọn service và GPU. Nếu thiếu quyền, dữ liệu hoặc quota, đánh dấu ca live còn mở.
- Ghi biên bản gồm revision, wheel, môi trường, lệnh tái lập, kết quả từng luồng, số đo trước/sau và hạn chế còn lại. Dùng đầu vào thử, lọc token và URL phiên. Chỉ đề xuất chuyển Qwen sang repo riêng khi cả hai ứng dụng đã chạy được dựa trên hợp đồng bản cài và mọi phụ thuộc checkout còn lại đã có chủ sở hữu rõ ràng.
- Kế hoạch tách test cho quyết định tách repo:
  - `test_qwen_*`, phần Qwen của `test_desktop` và test chat-demo chuyển theo ứng dụng;
  - KGL giữ test cho adapter, launcher chung, vòng đời worker và forward, dùng ứng dụng giả;
  - M2 thay tài nguyên Web Chat trong test static của KGL bằng fixture nhỏ, tách test theo chủ sở hữu kể cả khi cùng repo. Chạy nhóm test lõi khi thư mục examples vắng mặt; đến khi tách repo chỉ cần chuyển các test ứng dụng;
  - repo Qwen ghim phạm vi phiên bản KGL và chạy smoke test với wheel đã phát hành.

## Rủi ro và cách xử lý

| Rủi ro | Dấu hiệu | Cách xử lý |
|---|---|---|
| API công bố sớm rồi phải đổi | M1 phát sinh tham số mới sau khi chuyển Qwen | Chỉ đưa vào `__all__` sau lát cắt đầu. Trước đó đặt trong module có ghi chú thử nghiệm. |
| Đổi snippet làm hỏng worker đang chạy | Lỗi "legacy server" sau nâng cấp | Phân biệt snippet, metadata và HTTP. Test wheel ứng viên với fixture v2 đang chạy và phiên bản không hỗ trợ; giữ identity và ghi hướng phục hồi trong changelog. |
| SDK Kaggle hoặc API phiên thay đổi | `inspect_sdk` lỗi, create trả schema lạ | Giữ bản ghim, đánh dấu tạo phiên tự động là tùy chọn, attach URL vẫn dùng được. |
| Thiếu quota hoặc ngân sách GPU cho M3/M4 | Không cấp được 2×T4 | Nghiệm thu offline trước. Gom phép đo live vào một đợt. Ghi rõ ca live còn mở. |
| Phạm vi trượt sang tính năng Qwen | Thay đổi UI hoặc prompt lọt vào nhánh KGL | Thay đổi nào không phục vụ đích nghiệm thu thì chuyển sang kế hoạch Qwen. |

**Thứ tự triển khai:** định danh working tree → M0, gồm D1–D6 → M1 → M2 → M3 → M4. Lấy baseline offline ở M0. Thực hiện M3 trên đường chạy đã ổn định, đo live cùng đợt M4. Thay đổi mã đầu tiên nên là một lát cắt nhỏ ở M1:

1. Viết test tạo mới/dùng lại, ghi nhận instance trước ready và lỗi khi chờ ready.
2. Đưa start ra khỏi parser.
3. Chuyển đúng một caller Qwen là `Qwen.prepare`.

Sau lát cắt này mới quyết định API tiếp theo dựa trên các phụ thuộc còn lại. Lát cắt hai hoàn thiện health/stop và lỗi có mã, gồm cả ca `absent`, mất phản hồi, save sau ready thất bại và race đổi session. Hoàn thành ranh giới adapter GPU theo D1 trước khi chạy nghiệm thu hai ứng dụng ở M2.
