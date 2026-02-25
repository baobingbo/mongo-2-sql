#!/usr/bin/env python3
"""
构建测试脚本 - 测试打包配置是否正确
"""

import os
import sys
import subprocess
import shutil
from pathlib import Path
import glob
import threading


def test_build_process():
    """测试构建过程"""
    print("=" * 60)
    print("构建过程测试")
    print("=" * 60)
    
    # 检查当前目录
    current_dir = Path.cwd()
    
    # 检查 setup.py 是否存在
    setup_py = current_dir / "setup.py"
    if not setup_py.exists():
        print("❌ setup.py 不存在")
        return
    
    print(f"✅ 找到 setup.py: {setup_py}")
    
    current_dir = current_dir.joinpath("src")
    print(f"当前目录: {current_dir}")
    # 检查 pyproject.toml
    pyproject_toml = current_dir / "pyproject.toml"
    if pyproject_toml.exists():
        print(f"✅ 找到 pyproject.toml: {pyproject_toml}")
    
    # 检查 MANIFEST.in
    manifest_in = current_dir / "MANIFEST.in"
    if manifest_in.exists():
        print(f"✅ 找到 MANIFEST.in: {manifest_in}")
    
    print()
    print("📋 当前 .c 文件列表:")
    for c_file in current_dir.rglob("*.c"):
        print(f"  - {c_file}")
    
    print()
    print("📋 mongo_2_sql 目录下的 .c 文件:")
    mongo_dir = current_dir / "mongo_2_sql"
    if mongo_dir.exists():
        for c_file in mongo_dir.rglob("*.c"):
            print(f"  - {c_file}")
    
    print()
    print("📋 mongo_2_sql 目录下的 .py 文件:")
    if mongo_dir.exists():
        py_count = 0
        for py_file in mongo_dir.rglob("*.py"):
            if py_count < 10:  # 只显示前10个
                print(f"  - {py_file}")
            py_count += 1
        if py_count > 10:
            print(f"  ... 还有 {py_count - 10} 个 .py 文件")
        print(f"  总共: {py_count} 个 .py 文件")
    
    print()
    print("=" * 60)
    print("💡 预期行为:")
    print("- 构建时，选定的 .py 文件会被编译成 .c 文件")
    print("- 打包到 tar.gz 时，只包含 .c 文件，不包含 .py 源码")
    print("- 构建完成后，临时生成的 .c 文件会被清理")
    print("- 保留 __init__.py 文件以维持包结构")
    print("=" * 60)


def build_package():
    """执行构建命令"""
    print("\n🔧 开始构建包...")
    
    try:
        # 清理之前的构建产物
        if os.path.exists("build"):
            shutil.rmtree("build")
            print("✅ 清理 build 目录")
        
        if os.path.exists("dist"):
            shutil.rmtree("dist")
            print("✅ 清理 dist 目录")
        
        if glob.glob("*.egg-info"):
            for egg_info in glob.glob("*.egg-info"):
                shutil.rmtree(egg_info)
                print(f"✅ 清理 {egg_info}")
        
        # 执行构建命令
        result = subprocess.run([
            "uv", "build", 
        ], capture_output=True, text=True, cwd=os.getcwd())
        
        if result.returncode == 0:
            print("✅ 构建成功!")
            print("构建输出:")
            print(result.stdout)
            
            # 检查生成的文件
            dist_dir = Path("dist")
            if dist_dir.exists():
                print(f"\n📦 生成的分发文件:")
                for file in dist_dir.iterdir():
                    print(f"  - {file} ({file.stat().st_size} bytes)")
            for egg_info in glob.glob("src/**/*.egg-info", recursive=True):
                shutil.rmtree(egg_info)
        else:
            print("❌ 构建失败!")
            print("错误输出:")
            print(result.stderr)
            
    except FileNotFoundError:
        print("❌ 找不到 Python 解释器，请确保虚拟环境已激活")
    except Exception as e:
        print(f"❌ 构建过程中出现错误: {e}")


def upload_to_pypi() -> None:
    """将当前 dist 中的包上传到 PyPI。"""
    print("\n🚀 开始上传到 PyPI...")
    try:
        # 使用 twine 上传到 PyPI（需要提前安装并配置 .pypirc）
        result = subprocess.run(
            [sys.executable, "-m", "twine", "upload", "dist/*"],
            capture_output=True,
            text=True,
            cwd=os.getcwd(),
        )
        if result.returncode == 0:
            print("✅ 上传成功！")
            print(result.stdout)
        else:
            print("❌ 上传失败！")
            print(result.stderr)
    except FileNotFoundError:
        print("❌ 未找到 twine，请先安装: pip install twine")
    except Exception as e:
        print(f"❌ 上传过程中出现错误: {e}")


def prompt_upload_to_pypi(timeout: int = 30) -> None:
    """在命令行中交互式询问是否上传到 PyPI。

    - 输入 y 或 Y: 执行上传
    - 输入其他任意键: 直接退出
    - 30 秒内无输入: 超时退出
    """
    print("\n是否将当前构建上传到 PyPI? [y/N] (30 秒后自动取消)")

    user_input = {"value": None}

    def _read_input():
        try:
            user_input["value"] = input().strip()
        except EOFError:
            user_input["value"] = None

    t = threading.Thread(target=_read_input, daemon=True)
    t.start()
    t.join(timeout)

    if t.is_alive():
        print("\n⏰ 30 秒内未输入，取消上传。")
        return

    choice = user_input["value"] or ""
    if choice.lower() == "y":
        upload_to_pypi()
    else:
        print("未选择上传，脚本结束。")


if __name__ == "__main__":
    test_build_process()
    build_package()
    prompt_upload_to_pypi()