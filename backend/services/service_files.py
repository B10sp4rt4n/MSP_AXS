"""Static PDF/JPEG/PNG validation and a separate private services namespace."""
import hashlib
import io
import os
from pathlib import PurePath
from urllib.parse import urlparse
import warnings

from fastapi import HTTPException
from PIL import Image, ImageOps, UnidentifiedImageError
from pypdf import PdfReader
from pypdf.generic import ArrayObject, DictionaryObject, IndirectObject

MAX_BYTES = 10 * 1024 * 1024
MIMES = {'.pdf': 'application/pdf', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.png': 'image/png'}
ACTIVE_PDF_KEYS = {'/JavaScript', '/JS', '/Launch', '/OpenAction', '/AA', '/EmbeddedFiles', '/RichMedia', '/XFA', '/AcroForm'}


def normalize_document(upload):
    data = upload.file.read(MAX_BYTES + 1)
    if not data or len(data) > MAX_BYTES:
        raise HTTPException(413, 'El archivo debe contener datos y pesar como máximo 10 MiB')
    extension = PurePath(upload.filename or '').suffix.lower()
    mime = MIMES.get(extension)
    if not mime or upload.content_type != mime:
        raise HTTPException(422, 'Usa un archivo PDF, JPEG o PNG con su formato correcto')
    try:
        if mime == 'application/pdf':
            if not data.startswith(b'%PDF-') or b'%%EOF' not in data[-1024:]:
                raise ValueError('Invalid PDF structure')
            reader = PdfReader(io.BytesIO(data), strict=True)
            if reader.is_encrypted or not 1 <= len(reader.pages) <= 200:
                raise ValueError('Encrypted or excessive pages')
            stack, seen, count = [reader.trailer], set(), 0
            while stack:
                node = stack.pop()
                if isinstance(node, IndirectObject):
                    key = (node.idnum, node.generation)
                    if key in seen:
                        continue
                    seen.add(key)
                    node = node.get_object()
                count += 1
                if count > 50000:
                    raise ValueError('PDF object limit')
                if isinstance(node, DictionaryObject):
                    if ACTIVE_PDF_KEYS.intersection(node.keys()):
                        raise ValueError('Active PDF')
                    stack.extend(node.values())
                elif isinstance(node, (ArrayObject, list)):
                    stack.extend(node)
        else:
            with warnings.catch_warnings():
                warnings.simplefilter('error', Image.DecompressionBombWarning)
                with Image.open(io.BytesIO(data)) as image:
                    if image.format != ('PNG' if mime == 'image/png' else 'JPEG') or image.width * image.height > 25000000:
                        raise ValueError('Image content mismatch')
                    image.load()
                    clean = ImageOps.exif_transpose(image).convert('RGB')
                    output = io.BytesIO()
                    clean.save(output, format='PNG' if mime == 'image/png' else 'JPEG', **({} if mime == 'image/png' else {'quality': 95}))
                    data = output.getvalue()
                    if len(data) > MAX_BYTES:
                        raise ValueError('Normalized image too large')
    except (HTTPException,):
        raise
    except Exception:
        raise HTTPException(422, 'El archivo no es un documento estático válido; revisa el PDF o la imagen')
    return data, mime, hashlib.sha256(data).hexdigest()


class PrivateServiceStore:
    def __init__(self):
        self.token = os.getenv('BLOB_READ_WRITE_TOKEN')
        if not self.token:
            raise HTTPException(503, 'El almacenamiento privado de recibos no está configurado')

    def put(self, key, data, mime):
        from vercel import blob
        result = blob.put(key, data, access='private', content_type=mime,
                          add_random_suffix=False, overwrite=False, token=self.token)
        parsed = urlparse(result.url)
        if result.pathname != key or parsed.scheme != 'https' or not (parsed.hostname or '').endswith('.private.blob.vercel-storage.com'):
            raise RuntimeError('Private services storage mismatch')

    def read(self, key):
        from vercel import blob
        result = blob.get(key, access='private', token=self.token, timeout=20, use_cache=False)
        if result is None or result.status_code != 200:
            raise HTTPException(503, 'No se pudo recuperar el documento privado')
        if len(result.content) > MAX_BYTES:
            raise HTTPException(503, 'No se pudo verificar el documento privado')
        return result.content

    def delete(self, key):
        from vercel import blob
        blob.delete(key, token=self.token)
