import os
import time
from pathlib import Path
import paramiko
from datetime import datetime

# === CẤU HÌNH KẾT NỐI PYNQ ===
PYNQ_IP = "192.168.2.99"
PYNQ_USER = "xilinx"
PYNQ_PASS = "xilinx"
PYNQ_BASE_DIR = "/home/xilinx"  # Thư mục gốc trên PYNQ

# ==== Cấu hình tên file Vivado ====
BIT_FILE = "system_integration_bd_wrapper.bit"
HW_FOLDER = "system_integration_bd"

# ==== DANH SÁCH FILE CẦN COPY (Nguồn -> Đích) ====
# Có thể dùng biến {project_name}, {BIT_FILE}, {HW_FOLDER}, {remote_project_dir} để tự động điền
FILES_TO_COPY = [
    {
        "label": "BIT",
        "src": "{project_name}.runs/impl_1/{BIT_FILE}",
        "dst": "{remote_project_dir}/{project_name}.bit"
    },
    {
        "label": "HWH",
        "src": "{project_name}.gen/sources_1/bd/{HW_FOLDER}/hw_handoff/{HW_FOLDER}.hwh",
        "dst": "{remote_project_dir}/{project_name}.hwh"
    },
    {
        "label": "Script to run python",
        "src": "runme.sh",
        "dst": "{remote_project_dir}/runme.sh"
    },        
    {
        "label": "Python fetchs the design ",
        "src": "systemtest.py",
        "dst": "{remote_project_dir}/systemtest.py"
    },    
    # Ví dụ thêm file thứ 3 (như script Python test hoặc file cấu hình khác):
    # {
    #     "label": "TEST_SCRIPT",
    #     "src": "scripts/test_overlay.py",
    #     "dst": "{remote_project_dir}/test_overlay.py"
    # },
]

# ==== DANH SÁCH LỆNH CHẠY TRÊN PYNQ SAU KHI COPY XONG ====
# Hỗ trợ các biến: {project_name}, {remote_project_dir}, {PYNQ_PASS}
COMMANDS_TO_RUN = [
    {
        "label": "Chuẩn hóa định dạng dòng Linux (fix lỗi CRLF từ Windows)",
        "cmd": "sed -i 's/\\r$//' {remote_project_dir}/runme.sh",
        "enabled": True
    },
    {
        "label": "Cấp quyền thực thi cho runme.sh",
        "cmd": "chmod +x {remote_project_dir}/runme.sh",
        "enabled": True
    },
    {
        "label": "Chạy script runme.sh",
        # cd vào đúng thư mục dự án rồi mới chạy để script tìm thấy file .bit/.hwh
        "cmd": "cd {remote_project_dir} && ./runme.sh",
        "enabled": True  # Đổi thành False nếu bạn chỉ muốn copy & chmod mà chưa muốn chạy ngay
    },
    # Ví dụ nếu muốn chạy trực tiếp python bằng quyền sudo (PYNQ thường cần sudo để nạp bitstream):
    # {
    #     "label": "Chạy trực tiếp systemtest.py với sudo",
    #     "cmd": "cd {remote_project_dir} && echo {PYNQ_PASS} | sudo -S python3 systemtest.py",
    #     "enabled": False
    # }
]
# =================================================

def get_file_info(file_path):
    """Lấy thời điểm sửa đổi và khoảng thời gian so với hiện tại"""
    mtime = os.path.getmtime(file_path)
    mod_time = datetime.fromtimestamp(mtime)
    diff = datetime.now() - mod_time
    
    total_seconds = int(diff.total_seconds())

    days, remainder = divmod(total_seconds, 86400)
    hours, remainder = divmod(remainder, 3600)
    minutes, seconds = divmod(remainder, 60)

    parts = []
    if days > 0:
        parts.append(f"{days} ngày")
    if hours > 0:
        parts.append(f"{hours} giờ")
    if minutes > 0:
        parts.append(f"{minutes} phút")
    if seconds > 0 or not parts:
        parts.append(f"{seconds} giây")

    time_str = f"{' '.join(parts)} trước"
        
    return mod_time.strftime("%Y-%m-%d %H:%M:%S"), time_str

def execute_remote_commands(ssh, path_vars):
    """Thực thi danh sách lệnh trên PYNQ và in log trực tiếp"""
    active_cmds = [c for c in COMMANDS_TO_RUN if c.get("enabled", True)]
    if not active_cmds:
        return

    print("-" * 45)
    print("⚙️  BẮT ĐẦU CHẠY LỆNH TRÊN PYNQ:")

    for item in active_cmds:
        label = item["label"]
        cmd = item["cmd"].format(**path_vars)
        print(f"\n▶️  {label}")
        print(f"   $ {cmd}")

        # get_pty=True giúp nhận output theo thời gian thực và hỗ trợ lệnh sudo nếu cần
        stdin, stdout, stderr = ssh.exec_command(cmd, get_pty=True)
        
        # Tự động gửi mật khẩu cho sudo nếu lệnh có chứa từ khóa "sudo"
        if "sudo" in cmd or "runme.sh" in cmd:
            stdin.write(f"{path_vars['PYNQ_PASS']}\n")
            stdin.flush()        
        
        # Đọc và in từng dòng output ngay khi PYNQ trả về
        for line in iter(stdout.readline, ""):
            print(f"   | {line.rstrip()}")

        exit_status = stdout.channel.recv_exit_status()
        if exit_status == 0:
            print(f"   ✅ Hoàn tất (Exit code: 0)")
        else:
            print(f"   ❌ Lệnh gặp lỗi (Exit code: {exit_status}) - Dừng chuỗi lệnh!")
            break

def collect_and_upload():
    current_dir = Path.cwd()
    project_name = current_dir.name
    remote_project_dir = f"{PYNQ_BASE_DIR}/{project_name}"
    
    # Bộ từ điển dùng để điền tự động các biến vào đường dẫn và lệnh
    path_vars = {
        "project_name": project_name,
        "BIT_FILE": BIT_FILE,
        "HW_FOLDER": HW_FOLDER,
        "remote_project_dir": remote_project_dir,
        "PYNQ_PASS": PYNQ_PASS
    }
    
    print(f"🚀 Dự án: {project_name}")
    print("-" * 45)

    valid_files_to_copy = []

    # 1. Kiểm tra từng file trong danh sách cấu hình
    for item in FILES_TO_COPY:
        label = item["label"]
        src_rel = item["src"].format(**path_vars)
        src_path = current_dir / src_rel
        dst_path = item["dst"].format(**path_vars)

        if src_path.exists():
            m_date, diff = get_file_info(src_path)
            print(f"📝 {label} found: {m_date} ({diff})")
            valid_files_to_copy.append((label, src_path, dst_path))
        else:
            print(f"⚠️ {label} NOT FOUND at: {src_path} (Đã bỏ qua)")

    # 2. Kiểm tra xem có file nào hợp lệ không
    if not valid_files_to_copy:
        print("\n❌ Không tìm thấy bất kỳ file nào hợp lệ để tải lên!")
        input("\nBấm phím bất kì để kết thúc...")
        return

    # 3. Tiến hành kết nối, upload và chạy lệnh
    try:
        print("-" * 45)
        print(f"📡 Đang kết nối tới PYNQ ({PYNQ_IP})...")
        ssh = paramiko.SSHClient()
        ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        ssh.connect(PYNQ_IP, username=PYNQ_USER, password=PYNQ_PASS)

        sftp = ssh.open_sftp()
        
        for label, src_path, dst_path in valid_files_to_copy:
            remote_folder = os.path.dirname(dst_path)
            # Dùng exec_command kèm đọc exit_status để đảm bảo tạo thư mục xong mới sftp.put
            _, stdout, _ = ssh.exec_command(f"mkdir -p {remote_folder}")
            stdout.channel.recv_exit_status()
            
            print(f"📤 Uploading {label} -> {dst_path}... ", end="", flush=True)
            sftp.put(str(src_path), dst_path)
            print("OK")

        sftp.close()
        
        print("-" * 45)
        print(f"✅ Đã tải lên {len(valid_files_to_copy)} file.")

        # 4. Thực thi danh sách lệnh trên thiết bị
        execute_remote_commands(ssh, path_vars)

        ssh.close()
        print("-" * 45)
        print(f"💡 Trong Jupyter, bạn có thể gọi: Overlay('{project_name}.bit')")

    except Exception as e:
        print(f"\n❌ LỖI THỰC THI: {e}")

    print("-" * 45)
    input("Bấm phím bất kì để kết thúc...")

if __name__ == "__main__":
    collect_and_upload()