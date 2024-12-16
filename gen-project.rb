require 'csv'
require 'fzf'
require 'pry'

input_file = 'input.csv'

db = []
CSV.foreach('db.csv', headers: true) do |row|
  db << row.to_h
end

data = []
CSV.foreach(input_file, headers: true) do |row|
  data << row.to_h.transform_keys(&:upcase)
end

binding.pry