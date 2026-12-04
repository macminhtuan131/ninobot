# Thu dữ liệu Nino thật để hiệu chỉnh mô phỏng

Trên Pi `d@192.168.0.110`, bộ thu nằm trong `~/nino-real-test/tools/sim_collection`.
Mỗi bag dài 60 giây và lưu dưới `~/nino-real-test/real_data/sim_calibration`.
Recorder ghi từ stack đang chạy. Người vận hành điều khiển bằng teleop có guard.

| Thứ tự | Bài | Dùng để đối chiếu với mô phỏng |
|---|---|---|
| 1 | [Đứng yên](recipes/stationary.md) | Bias và nhiễu IMU, độ ổn định timestamp, encoder khi yên |
| 2 | [Tiến rồi dừng](recipes/straight.md) | Lệnh cuối tới phản hồi từng bánh, chênh trái và phải, chuyển vị đầu cuối |
| 3 | [Quay tại chỗ](recipes/yaw.md) | Phản hồi yaw, dấu hai bánh và ảnh hưởng của caster |
| 4 | [Gờ tròn cứng](recipes/rigid_bump.md) | Tiếp xúc và hồi phục bám tuyến cùng loại hình học với Recovery v4 |
| 5 | [Dây mềm](recipes/soft_cable.md) | Đo biến dạng và dịch chuyển để quyết định có cần mô hình dây riêng |

Một lượt khả thi mỗi bài trước. Sau lượt đạt QC, đề xuất ba lượt đo độc lập cùng điều kiện.
Giữ sàn, tải, caster ban đầu, chiều tiếp cận và profile giống nhau trong cùng nhóm.
Khai báo `development` hoặc `held_out` trước khi thu. Giữ dữ liệu lượt kẹt, dừng giữa chừng và lỗi.

## Chuẩn bị một lượt

```bash
cd ~/nino-real-test
CASE=$(bash tools/sim_collection/collect.sh prepare stationary)
printf '%s\n' "$CASE"
cat "$CASE/Bai_thu.md"
nano "$CASE/session.json"
bash tools/sim_collection/collect.sh check "$CASE"
```

Đổi `stationary` thành `straight`, `yaw`, `rigid_bump` hoặc `soft_cable` để tạo lượt mới.
Điền đơn vị SI theo tên trường. Để `null` khi chưa biết. Với gờ/dây, điền phần `obstacle` trong
`trial.json` trước khi chạy và ghi riêng biến dạng hoặc dịch chuyển sau thử.
`check` in kế hoạch. `ready` đọc publisher/type/owner trong graph. Cần kiểm mẫu mới và trạng thái guard tại chỗ.

Đo geometry một lần cho mỗi cấu hình tải. Dùng cân cho tổng khối lượng, thước hoặc caliper
cho đường kính bánh, khoảng cách tâm tiếp xúc trái/phải, gầm thấp nhất và caster.
Ghi vị trí tải và sai số dụng cụ. Muốn đo bán kính lăn có tải, dùng lượt riêng trên sàn phẳng
đủ dài để đo chuyển vị và góc bánh với sai số nhỏ, kiểm xe đi thẳng và góc encoder đáng tin cậy.
Giữ bán kính lăn là `null` nếu chưa đủ phép đo.

## Mở stack thử

Cắm STM32, kiểm cổng serial và dùng đúng môi trường ROS 2 trong [hướng dẫn teleop](../../docs/TELEOP.md).
Chỉ chạy một stack điều khiển tại một thời điểm. Với bài đứng yên có thể mở
`./scripts/run_teleop.sh` và để guard disarmed. LiDAR là tuỳ chọn. Stack teleop này không khởi LiDAR
hoặc Collision Monitor. Giữ vùng thử thông thoáng và người vận hành sẵn nút dừng phần cứng.

Với bài chuyển động, đặt biến `CASE` trong mỗi terminal theo đường dẫn đã in ở bước chuẩn bị.
Trong terminal bringup mới, chạy:

```bash
cd ~/nino-real-test
./scripts/run_teleop.sh "teleop_config:=$CASE/teleop_low_speed.yaml"
```

Trong terminal SSH tương tác thứ hai:

```bash
cd ~/nino-real-test
./scripts/teleop_keyboard.sh --params-file "$CASE/teleop_low_speed.yaml"
```

Màn hình bàn phím phải báo giới hạn **0,05 m/s và 0,10 rad/s**.
Sau khi source `scripts/env.sh`, kiểm `ros2 topic echo /teleop/status --once` và
`ros2 topic echo /motor_fb --once`. Xác nhận guard cũng báo cùng hai giới hạn.
Profile này giới hạn vận tốc yêu cầu. Bàn phím phát bước lệnh, vì vậy lưu trace lệnh thật
và ghi nhận rõ nếu muốn so với profile ramp 0,10 m/s².
Lưu tham số thực tế của hai node để đối chiếu sau:

```bash
mkdir -p "$CASE/config_snapshot"
ros2 param dump /teleop_guard > "$CASE/config_snapshot/teleop_guard.yaml"
ros2 param dump /nino_teleop_keyboard > "$CASE/config_snapshot/keyboard.yaml"
```

## Ghi, làm bài và kiểm dữ liệu

```bash
cd ~/nino-real-test
bash tools/sim_collection/collect.sh record "$CASE"
```

Chờ log recorder báo đang ghi và subscribe các topic cần thiết. Có thể xem
`tail -f "$CASE/raw/bag.log"` ở terminal riêng. Trong lượt motion, thực hiện enable và arm thủ công
theo hướng dẫn teleop, giữ input zero, kiểm `armed=true` và `ready=true`. Bắt đầu bài từ
ít nhất 5 giây baseline sau khi recorder đã nhận dữ liệu. Sau khi dừng, giữ xe yên tối thiểu 5 giây,
disarm/disable qua `./scripts/stop_teleop.sh` và để recorder đóng đủ thời lượng.
Dùng phím `k` hoặc Space để yêu cầu zero, dùng nút dừng phần cứng nếu xe tiếp tục chạy.

```bash
cat "$CASE/raw/manifest.json"
nano "$CASE/trial.json"
bash tools/sim_collection/collect.sh seal "$CASE"
```

Điền `outcome` và lý do, mốc đầu cuối, sự kiện quan sát kèm nguồn và độ bất định nếu biết.
`seal` đối chiếu hash raw và tạo hash annotation. `captured_not_calibrated` xác nhận việc ghi đã đóng
theo kiểm tra của recorder. Trước khi dùng để fit, kiểm thêm dấu/đơn vị hai bánh, timestamp, khoảng trống
và coverage các pha. Giữ request torque/MIT nếu xuất hiện để phát hiện phiên lẫn mode.

### Cách đưa về sim

- Tách từng backend. Pi teleop dùng STM32 velocity, còn Gazebo dùng wheel PI để tạo torque.
  Khớp đáp ứng tổng hợp từ lệnh ROS tới encoder trước. Chỉ điều chỉnh tham số mô phỏng nếu dự đoán tốt hơn trên holdout.
- Đo thước/mốc sàn tại cùng một điểm trên thân trước và sau lượt. Dùng cho dịch chuyển và hướng đầu cuối.
  Ước lượng slip hoặc latency thân theo thời gian cần reference độc lập có đồng bộ.
- Khi so gờ, dùng geometry và pose đo được, cùng sàn/tải và lịch lệnh đã ghi.
  So speed loss mỗi bánh, IMU theo trục đã kiểm, tỷ lệ vượt, lệch đầu cuối và chất lượng dừng.
  IMU spike chỉ là dấu hiệu va chạm. Ghi nhãn contact do người quan sát riêng.
- Giữ lệnh đã gửi, phản hồi bánh và thông số thực nghiệm riêng. Các bag này dùng cho SysID/validation.
  Khi chuyển dữ liệu về laptop, copy cả thư mục lượt và kiểm lại raw/hash annotation.
