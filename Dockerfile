FROM python:3.12-slim
RUN useradd --create-home lab
WORKDIR /lab
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
# Speech-to-text (MIT) and sound recognition, kept in the image so that nothing is downloaded during a session.
RUN python -c "from huggingface_hub import snapshot_download as get; \
get('Systran/faster-whisper-small', revision='536b0662742c02347bc0e980a01041f333bce120', local_dir='/models/whisper'); \
get('onnx-community/ast-finetuned-audioset-10-10-0.4593-ONNX', revision='2fe67046c486b8b8bc90a7b469239b2dec822f72', local_dir='/models/ast', allow_patterns=['*.json', 'onnx/model_quantized.onnx'])"
COPY app app
COPY examples examples
RUN chown -R lab examples
USER lab
WORKDIR /lab/app
CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "4000"]
