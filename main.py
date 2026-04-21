import json
from flask import Flask, jsonify, request
from pymongo import MongoClient
import redis

app = Flask(__name__)

mongo_client = MongoClient("mongodb://localhost:27017/")
db_mongo = mongo_client["automoviles"]
vehiculos = db_mongo["vehiculos"]

cache = redis.Redis(
    host="localhost",
    port=6379,
    db=2,
    decode_responses=True
)

# ─────────────────────────────────────
# Utilidad: calcula el TTL según reglas
# ─────────────────────────────────────
def calcular_ttl(data):
    nombre = data.get("nombre", "")
    descripcion = data.get("descripcion", "")

    # Regla 4: si la descripción tiene más de 20 caracteres, NO se cachea
    if len(descripcion) > 20:
        print(f"🚫 No se cachea → descripción tiene {len(descripcion)} caracteres (máx 20)")
        return None

    # Regla 1: nombre <= 5 caracteres → 15 segundos
    if len(nombre) <= 5:
        print(f"⏱️  TTL = 15s → '{nombre}' tiene {len(nombre)} caracteres (≤ 5)")
        return 15

    # Regla 2: nombre > 5 y <= 10 caracteres → 20 segundos
    elif len(nombre) <= 10:
        print(f"⏱️  TTL = 20s → '{nombre}' tiene {len(nombre)} caracteres (> 5 y ≤ 10)")
        return 20

    # Regla 3: nombre > 10 caracteres → 40 segundos
    else:
        print(f"⏱️  TTL = 40s → '{nombre}' tiene {len(nombre)} caracteres (> 10)")
        return 40


# ─────────────────────────────────────
# Utilidad: invalida caches globales
# ─────────────────────────────────────
def invalidar_cache_global():
    cache.delete("vehiculos:todos")
    cache.delete("vehiculos:count")
    print("🗑️  Cache global invalidado")


# ─────────────────────────────────────
# GET - Todos los vehículos
# ─────────────────────────────────────
@app.route("/vehiculos", methods=["GET"])
def get_vehiculos():
    en_cache = cache.get("vehiculos:todos")
    if en_cache:
        print("✅ CACHE HIT  → Lista completa servida desde Redis")
        return jsonify({"origen": "redis", "datos": json.loads(en_cache)})

    print("❌ CACHE MISS → Lista consultada en MongoDB")
    lista = list(vehiculos.find({}, {"_id": 0}))
    cache.set("vehiculos:todos", json.dumps(lista), ex=60)
    print(f"💾 Cache guardado → 'vehiculos:todos' ({len(lista)} registros, expira en 60s)")
    return jsonify({"origen": "mongo", "datos": lista})


# ─────────────────────────────────────
# GET - Contar vehículos
# ─────────────────────────────────────
@app.route("/vehiculos/count", methods=["GET"])
def count_vehiculos():
    en_cache = cache.get("vehiculos:count")
    if en_cache:
        print("✅ CACHE HIT  → Conteo servido desde Redis")
        return jsonify({"origen": "redis", "total": int(en_cache)})

    print("❌ CACHE MISS → Conteo consultado en MongoDB")
    total = vehiculos.count_documents({})
    cache.set("vehiculos:count", total, ex=60)
    print(f"💾 Cache guardado → 'vehiculos:count' = {total} (expira en 60s)")
    return jsonify({"origen": "mongo", "total": total})


# ─────────────────────────────────────
# GET - Vehículo por nombre
# ─────────────────────────────────────
@app.route("/vehiculos/<nombre>", methods=["GET"])
def get_vehiculo(nombre):
    en_cache = cache.get(f"vehiculo:{nombre}")
    if en_cache:
        print(f"✅ CACHE HIT  → '{nombre}' servido desde Redis")
        return jsonify({"origen": "redis", "datos": json.loads(en_cache)})

    print(f"❌ CACHE MISS → '{nombre}' consultado en MongoDB")
    vehiculo = vehiculos.find_one({"nombre": nombre}, {"_id": 0})
    if vehiculo:
        ttl = calcular_ttl(vehiculo)
        if ttl is not None:
            cache.set(f"vehiculo:{nombre}", json.dumps(vehiculo), ex=ttl)
            print(f"💾 Cache guardado → 'vehiculo:{nombre}' (expira en {ttl}s)")
        else:
            print(f"🚫 '{nombre}' NO guardado en cache (descripción > 20 caracteres)")
        return jsonify({"origen": "mongo", "datos": vehiculo})

    print(f"⚠️  '{nombre}' no encontrado en Redis ni en MongoDB")
    return jsonify({"error": "Vehículo no encontrado"}), 404


# ─────────────────────────────────────
# POST - Crear vehículo
# ─────────────────────────────────────
@app.route("/vehiculos", methods=["POST"])
def post_vehiculo():
    data = request.get_json()

    if not data or "nombre" not in data:
        return jsonify({"error": "El campo 'nombre' es requerido"}), 400

    if vehiculos.find_one({"nombre": data["nombre"]}):
        print(f"⚠️  '{data['nombre']}' ya existe en MongoDB")
        return jsonify({"error": "El vehículo ya existe"}), 409

    resultado = vehiculos.insert_one(data)
    data["_id"] = str(resultado.inserted_id)

    ttl = calcular_ttl(data)
    if ttl is not None:
        cache.set(f"vehiculo:{data['nombre']}", json.dumps(data), ex=ttl)
        print(f"💾 Cache guardado → 'vehiculo:{data['nombre']}' (expira en {ttl}s)")
    else:
        print(f"🚫 '{data['nombre']}' NO guardado en cache (descripción > 20 caracteres)")

    print(f"✅ '{data['nombre']}' guardado en MongoDB")
    invalidar_cache_global()

    return jsonify({"mensaje": "Vehículo creado", "datos": data}), 201


# ─────────────────────────────────────
# PUT - Actualizar vehículo
# ─────────────────────────────────────
@app.route("/vehiculos/<nombre>", methods=["PUT"])
def put_vehiculo(nombre):
    data = request.get_json()

    resultado = vehiculos.update_one({"nombre": nombre}, {"$set": data})

    if resultado.matched_count == 0:
        print(f"⚠️  '{nombre}' no encontrado para actualizar")
        return jsonify({"error": "Vehículo no encontrado"}), 404

    actualizado = vehiculos.find_one({"nombre": nombre}, {"_id": 0})
    ttl = calcular_ttl(actualizado)
    if ttl is not None:
        cache.set(f"vehiculo:{nombre}", json.dumps(actualizado), ex=ttl)
        print(f"💾 Cache actualizado → 'vehiculo:{nombre}' (expira en {ttl}s)")
    else:
        cache.delete(f"vehiculo:{nombre}")
        print(f"🚫 Cache eliminado → '{nombre}' (descripción > 20 caracteres)")

    print(f"✅ '{nombre}' actualizado en MongoDB")
    invalidar_cache_global()

    return jsonify({"mensaje": "Vehículo actualizado", "datos": actualizado})


# ─────────────────────────────────────
# DELETE - Eliminar vehículo
# ─────────────────────────────────────
@app.route("/vehiculos/<nombre>", methods=["DELETE"])
def delete_vehiculo(nombre):
    resultado = vehiculos.delete_one({"nombre": nombre})

    if resultado.deleted_count == 0:
        print(f"⚠️  '{nombre}' no encontrado para eliminar")
        return jsonify({"error": "Vehículo no encontrado"}), 404

    cache.delete(f"vehiculo:{nombre}")
    print(f"✅ '{nombre}' eliminado de MongoDB")
    print(f"🗑️  Cache eliminado → 'vehiculo:{nombre}'")
    invalidar_cache_global()

    return jsonify({"mensaje": f"Vehículo '{nombre}' eliminado"}), 200


if __name__ == "__main__":
    app.run(debug=True, port=5001)