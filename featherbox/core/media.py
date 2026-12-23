"""Limites de entrada para as ferramentas que abrem áudio e vídeo com o ffmpeg ou o ffprobe."""

# Leitores aceitos: só os que leem a mídia do próprio arquivo escolhido.
_FORMATS = (
    "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,mpegts,mpeg,asf,flv,"
    "wav,mp3,flac,ogg,aac,aiff,amr,w64,caf,"
    "loas,ac3,eac3,dts,mpegvideo,m4v,h264,hevc"  # faixas gravadas sem contêiner
)
# Opções de entrada: coloque sempre antes do "-i" (ou do arquivo, no ffprobe).
INPUT_LIMITS = ("-protocol_whitelist", "file", "-format_whitelist", _FORMATS)
