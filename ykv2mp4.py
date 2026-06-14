import os
import json
from urllib.parse import unquote
import subprocess
import sys
import shutil

temp_folder = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'temp')


def get_ffmpeg_path():
    # 优先使用系统 ffmpeg，找不到再回退到项目内置 ffmpeg。
    system_ffmpeg = shutil.which('ffmpeg')
    if system_ffmpeg:
        return system_ffmpeg
    exe_name = 'ffmpeg.exe' if os.name == 'nt' else 'ffmpeg'
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), 'ffmpeg',
                        exe_name)


def read_last_bytes(input_file, num_bytes):
    with open(input_file, 'rb') as f:
        f.seek(-num_bytes, 2)
        return f.read()


def unpack_files(packed_file, output_path):
    # ykv 文件尾部固定保留 16 字节，记录了元数据 JSON 的长度信息。
    last_16_bytes = read_last_bytes(packed_file, 16)
    size_info = last_16_bytes.decode('utf-8').strip()

    size_to_skip = int(size_info.split('\x00')[0].strip())

    with open(packed_file, 'rb') as f:
        # 从文件尾部回退，读出 URL 编码后的文件清单 JSON。
        f.seek(-(16 + size_to_skip), 2)
        json_data = f.read(size_to_skip)

    decoded_json = unquote(json_data.decode('utf-8'))
    files_info = json.loads(decoded_json)

    info_input_file = os.path.join(output_path, 'info.json')
    with open(info_input_file, 'w', encoding='utf-8') as info_f:
        json.dump(files_info, info_f, indent=2)

    for file_info in files_info:
        filename = file_info['name']
        if filename == 'dbInfo':
            # 仅做提示：部分付费阶段数据可能导致转换失败。
            pay_info = json.loads(
                file_info['info']['configInfo']['ups']['data']['data']
                ['controller']['pay_info_ext'])['stage']
            if pay_info != '':
                print('Conversion may fail.')
                #return 0, 0
            break

    count = 0
    ext = None

    with open(packed_file, 'rb') as packed_f:
        for file_info in files_info:
            filename = file_info['name']
            if filename == 'dbInfo':
                continue
            offset = file_info['offset']
            size = file_info['size']

            packed_f.seek(offset)
            content = packed_f.read(size)

            if content[:2] == b'YK':
                # 视频分片前 34 字节是容器头，需剥离后再交给 ffmpeg concat。
                content = content[34:]  # Skip the first 34 bytes
                count += 1
                ext = filename.split('.')[-1]

            output_file = os.path.join(output_path, filename)
            with open(output_file, 'wb') as out_f:
                out_f.write(content)

    return count, ext


def ykv2mp4(input_file, output_file):
    try:
        count, ext = unpack_files(input_file, temp_folder)
    except Exception as exc:
        print(f'Failed to unpack "{input_file}": {exc}')
        return

    if count == 0 or not ext:
        print(f'Failed to convert "{input_file}": no playable segments found.')
        return

    os.makedirs(os.path.dirname(output_file), exist_ok=True)

    ffmpeg_path = get_ffmpeg_path()
    txt_path = os.path.join(temp_folder, 'video.txt')

    with open(txt_path, 'wb') as out_f:
        # 生成 ffmpeg concat 清单，按 1..N 顺序拼接分片。
        for i in range(1, count + 1):
            out_f.write(
                f"file '{os.path.join(temp_folder, f'{i}.{ext}')}'\n".encode(
                    'utf-8'))

    args = [
        '-f', 'concat', '-safe', '0', '-i', txt_path, '-c', 'copy', '-y',
        output_file
    ]
    try:
        subprocess.run([ffmpeg_path] + args, check=True)
    except FileNotFoundError:
        print('Failed to run ffmpeg: executable not found.')
    except subprocess.CalledProcessError as exc:
        print(
            f'ffmpeg failed with exit code {exc.returncode} for "{input_file}".'
        )


def process_folder(input_folder, output_folder):
    # 递归遍历目录，仅处理 .ykv 文件并保持目录结构输出。
    for entry in os.scandir(input_folder):
        if entry.is_file():
            if entry.name.endswith(".ykv"):
                print(entry.path)
                output_file = os.path.join(output_folder,
                                           entry.name.replace('.ykv', '.mp4'))
                if os.path.exists(output_file):
                    print('Skipped.')
                else:
                    ykv2mp4(entry.path, output_file)
        elif entry.is_dir():
            process_folder(entry.path, os.path.join(output_folder, entry.name))


def main():
    os.makedirs(temp_folder, exist_ok=True)
    try:
        if len(sys.argv) < 2:
            print('Usage:')
            print('  python ykv2mp4.py <input.ykv> [output.mp4]')
            print('  python ykv2mp4.py <input_folder> <output_folder>')
            print('  python ykv2mp4.py <input1.ykv> <input2.ykv> ...')
            return

        if os.path.isfile(sys.argv[1]):
            input_files = sys.argv[1:]

            # Single input file + explicit output file
            if len(sys.argv) == 3 and sys.argv[2].lower().endswith('.mp4'):
                ykv2mp4(sys.argv[1], sys.argv[2])
            else:
                # 多输入文件模式：默认输出到每个输入文件所在目录的 out 子目录。
                for input_file in input_files:
                    name = os.path.basename(input_file).replace('.ykv', '.mp4')
                    output_folder = os.path.join(os.path.dirname(input_file),
                                                 'out')
                    os.makedirs(output_folder, exist_ok=True)
                    ykv2mp4(input_file, os.path.join(output_folder, name))
        else:
            if len(sys.argv) < 3:
                print(
                    'Usage: python ykv2mp4.py <input_folder> <output_folder>')
                return
            input_folder = sys.argv[1]
            output_folder = sys.argv[2]
            os.makedirs(output_folder, exist_ok=True)
            process_folder(input_folder, output_folder)

        print('Done.')
    finally:
        # 无论成功或失败都清理临时目录，避免残留中间文件。
        shutil.rmtree(temp_folder, ignore_errors=True)


if __name__ == "__main__":
    main()
