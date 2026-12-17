"""配乐生成域（music）：ACE-Step 1.5 本地 BGM 生成（audio.cpp）与云端 Fun-Music。

分层：generator（情绪→请求参数，纯函数）/ audiocpp_music（audio.cpp 单文件 GGUF 适配）/
cloud（云端引擎）。产物是 48kHz wav，由 api/bgm.py 转码入库——本域不碰 bgm_tracks
表与曲库目录。
"""
