require_relative '../lib/camdb'
require 'pry'

db = CamDb.new([
  "panasonic",
])

data = db.data

binding.pry