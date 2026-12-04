# Đứng yên 60 giây

Đặt xe trên sàn phẳng, bánh và caster chịu tải như bài chuyển động. Giữ motor disable.
Không chạm, đẩy hoặc nhấc xe trong lúc ghi. Ghi vị trí lắp IMU, tải, loại sàn và trạng thái nguồn.
Nếu xe bị chạm hoặc rung do môi trường, ghi thời điểm ước lượng vào `trial.json`.

Đọc raw IMU, encoder hai bánh và motor status. Báo mean/std IMU, dấu gravity ở tư thế này,
encoder drift và gap nguồn. Một tư thế nằm ngang chưa đủ xác minh yaw mounting hoặc gyro scale.
